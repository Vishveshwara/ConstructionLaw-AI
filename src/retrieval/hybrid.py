from collections import defaultdict
from functools import lru_cache
import re
from time import perf_counter

from qdrant_client import models
from qdrant_client.http.exceptions import ApiException
from rank_bm25 import BM25Plus

from src.agents.sources import requested_editions
from src.retrieval.models import tokenize
from src.schemas import Scope


def reciprocal_rank_fusion(*lists: list[str], k: int = 60) -> list[tuple[str, float]]:
    scores = defaultdict(float)
    for results in lists:
        for rank, identifier in enumerate(dict.fromkeys(results), start=1):
            scores[identifier] += 1 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


class Search:
    def __init__(self, snapshot, client=None, encoder=None, reranker=None):
        if encoder is not None and snapshot.model != encoder.identity:
            raise ValueError("Embedding configuration differs from the snapshot. Rebuild or use its encoder.")
        self.snapshot = snapshot
        self.client = client
        self.encoder = encoder
        self.reranker = reranker
        # Keep cached passages within their owning index, including session uploads.
        self._sparse = lru_cache(maxsize=16)(self._sparse)

    def _sparse(self, editions: tuple[str, ...]):
        passages = [p for p in self.snapshot.passages.values() if p.edition in editions]
        if not passages:
            return passages, None, []
        tokens = [set(tokenize(p.search_text)) for p in passages]
        return passages, BM25Plus([tokenize(p.search_text) for p in passages]), tokens

    def lookup(self, query: str, scope: Scope):
        """Resolve instrument names before matching identical numbers in unrelated laws."""
        targets = [] if scope.edition else requested_editions(query, scope, {})
        trace = self.search(query, scope, allowed_editions=frozenset(targets) if targets else None)
        identifiers = dict.fromkeys(key for rows in trace["rankings"].values() for key, _ in rows[:30])
        return trace | {"snapshot": self.snapshot.id, "citations": {key: self.citation(key) for key in identifiers}}

    def search(self, query: str, scope: Scope, *, use_exact: bool = True, rerank: bool = True,
               model_allowed: bool = False, dense_ablation: bool = False,
               allowed_editions: frozenset[str] | None = None) -> dict:
        eligible = tuple(sorted(edition for edition, source in self.snapshot.sources.items()
                               if (allowed_editions is None or edition in allowed_editions)
                               and (not model_allowed or source.allow_model) and scope.allows(source)))
        timings = {}
        for key in ("dense", "sparse", "rerank"):
            timings[key] = 0.0
        rankings = {"sparse": [], "dense": [], "fused": [], "dense_reranked": [], "reranked": [],
                    "exact": [], "references": []}
        warnings = []
        truncated = 0
        terms = set(tokenize(query))
        if not eligible or not terms:
            return {"rankings": rankings, "ms": timings, "result": [], "eligible": eligible,
                    "warnings": warnings, "truncated_pairs": truncated}

        start = perf_counter()
        passages, bm25, tokens = self._sparse(eligible)
        if bm25 is not None:
            scores = bm25.get_scores(sorted(terms))
            rankings["sparse"] = sorted(((p.id, float(score)) for p, score, t in
                                          zip(passages, scores, tokens, strict=True) if t & terms),
                                         key=lambda item: (-item[1], item[0]))[:30]
        timings["sparse"] = (perf_counter() - start) * 1000
        if self.encoder is not None and self.client is not None:
            start = perf_counter()
            self._dense(query, eligible, rankings, warnings)
            timings["dense"] = (perf_counter() - start) * 1000
        rankings["fused"] = reciprocal_rank_fusion(
            [p for p, _ in rankings["dense"]], [p for p, _ in rankings["sparse"]]
        )
        if self.reranker and rerank:
            start = perf_counter()
            stages = {"reranked": [identifier for identifier, _ in rankings["fused"][:20]]}
            if dense_ablation:
                stages["dense_reranked"] = [identifier for identifier, _ in rankings["dense"][:20]]
            ids = list(dict.fromkeys(identifier for stage in stages.values() for identifier in stage))
            texts = [self.snapshot.passages[p].search_text for p in ids]
            scores = self.reranker.score(query, texts) if texts else []
            truncated = self.reranker.truncated_pairs(query, texts) if texts else 0
            scored = dict(zip(ids, scores, strict=True))
            for stage, members in stages.items():
                rankings[stage] = sorted(((p, scored[p]) for p in members), key=lambda item: (-item[1], item[0]))
            timings["rerank"] = (perf_counter() - start) * 1000
        if use_exact:
            match = re.search(r"\b(rule|section|regulation|clause)\s+"
                              r"(\d+(?:\.\d+)*(?:\s*[-–]\s*[a-z]+|[a-z])?)\b", query, re.I)
            if match:
                kind, number = match.groups()
                number = re.sub(r"\s*[-–]\s*", "-", number)
                label = f"{kind} {number}".casefold()
                rankings["exact"] = [(p.id, 1.0) for p in passages if p.provision.casefold() == label]
                # A remedy may be in a different provision that cites the one in the question.
                reference = re.compile(rf"\b{kind}\s+{re.escape(number)}\b", re.I)
                keywords = {t for t in terms if len(t) >= 5 and t != kind.casefold()}
                refs = []
                for p in passages:
                    if p.provision.casefold() != label and reference.search(p.text):
                        words = tokenize(p.text)
                        heading = set(words[:12])
                        score = sum(1 + (word in heading) for word in keywords.intersection(words))
                        if score:
                            refs.append((p.id, score))
                rankings["references"] = sorted(refs, key=lambda item: (-item[1], item[0]))
            elif form := re.search(r"\b(?i:form)\s+['‘’]?([A-Z])\b", query):
                label = f"form {form[1].lower()}"
                rankings["exact"] = [(p.id, 1.0) for p in passages if p.provision.casefold() == label]
        ranking = rankings["reranked"] or rankings["fused"]
        exact = rankings["exact"]
        ordered = list(dict.fromkeys(p for p, _ in exact[:2] + rankings["references"][:1] + exact[2:] + ranking))
        return {"rankings": rankings, "ms": timings, "result": ordered[:5], "eligible": eligible,
                "warnings": warnings, "truncated_pairs": truncated}

    def citation(self, identifier: str) -> dict:
        passage = self.snapshot.passages[identifier]
        source = self.snapshot.sources[passage.edition]
        url = (f"/v1/uploaded-documents/{source.edition}" if source.edition.startswith("upload-")
               else str(source.url).split("#", 1)[0])
        return {
            "evidence_id": identifier, "title": source.title, "edition": source.edition,
            "authority": source.authority, "state": source.state, "synthetic": source.demo_only,
            "provision": passage.provision, "review_status": source.review_status,
            "reference_only": source.reference_only, "amends_edition": source.amends_edition,
            "spans": [{"page": span.pdf_page, "printed_page": span.printed_page,
                       "excerpt": span.text.strip() if source.allow_excerpt else None,
                       "url": f"{url}#page={span.pdf_page}"}
                      for span in passage.spans],
        }

    def _dense(self, query, eligible, rankings, warnings):
        vector = self.encoder.encode([query], query=True)[0]
        try:
            dense = self.client.query_points(
                self.snapshot.collection, query=vector, limit=30,
                query_filter=models.Filter(must=[models.FieldCondition(
                    key="edition", match=models.MatchAny(any=list(eligible))
                )])
            ).points
        except ApiException:
            warnings.append("Dense search unavailable. Used scoped keyword search.")
        except ValueError:
            # Embedded Qdrant raises ValueError when the indexed collection is missing.
            if self.client.collection_exists(self.snapshot.collection):
                raise
            warnings.append("Dense search collection is missing. Used scoped keyword search.")
        else:
            rankings["dense"] = [(str(point.id), point.score) for point in dense]
