from contextlib import closing
import sqlite3


def report_title(question):
    title = " ".join((question or "").split()).rstrip("?")
    return (title[:117].rstrip() + "…") if len(title) > 120 else title or "Research report"


def saved_report(saver, identifier):
    saved = saver.get_tuple({"configurable": {"thread_id": identifier}})
    if saved is None:
        return None
    values = saved.checkpoint["channel_values"]
    report = values.get("report")
    if report is not None:
        report = {"title": report_title(values.get("question")), "created_at": saved.checkpoint["ts"]} | report
    return {"run_id": identifier, "report": report, "events": values.get("events", [])}


def list_reports(database, saver):
    saver.setup()
    with closing(sqlite3.connect(database)) as db:
        identifiers = db.execute(
            "SELECT thread_id FROM checkpoints WHERE checkpoint_ns = '' "
            "GROUP BY thread_id ORDER BY max(checkpoint_id) DESC"
        ).fetchall()
    reports = []
    for (identifier,) in identifiers:
        run = saved_report(saver, identifier)
        if run and run["report"]:
            details = run["report"]
            reports.append({"run_id": identifier, **{
                field: details.get(field) for field in ("title", "created_at", "duration_seconds", "status")
            }})
    return reports
