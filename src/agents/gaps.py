"""Explain scope failures without using unapproved excerpts or generating a legal conclusion."""
import re


def scope_gap(question, scope):
    if scope.mode != "project_assessment":
        return "No model-approved source matches this research scope."
    text = question.casefold()
    prefix = (f"No eligible source verified for {scope.state} on {scope.as_of} "
              "establishes the requested assessment. ")
    if "survey" in text or "zoning" in text or "land use" in text:
        return prefix + ("To assess the parcel, provide its revenue village or ward, survey details "
                         "and the applicable zoning or land-use map extract.")
    if re.search(r"\bdelegat\w*|who (?:can|may|has).*inspect", text):
        authority = "CMDA " if "cmda" in text else ""
        return prefix + f"Verify the inspecting authority against a current {authority}delegation order."
    if "portal" in text and re.search(r"\b(upload|menu|fil\w*|workflow|steps?)\b", text):
        procedure = "completion-certificate " if "completion certificate" in text else ""
        return prefix + (f"Identifying the portal alone cannot verify the current {procedure}filing workflow. "
                         "Check the official portal manual or obtain confirmation from the authority.")
    if "rera" in text and re.search(r"\bregister(?:ed)?\b|registration (?:number|no\b)", text):
        return prefix + ("To confirm project registration and its number, check a verified registry entry "
                         "or registration certificate matching the project and phase.")
    if re.search(r"\b(development control|setback|road width|building rules)\b", text):
        location = "Pune and Maharashtra" if scope.state == "IN-MH" and "pune" in text else scope.state
        return prefix + f"Provide the applicable local and state development control regulations for {location}."
    return prefix + "Check the jurisdiction and date, or provide a current official source for the requested decision."
