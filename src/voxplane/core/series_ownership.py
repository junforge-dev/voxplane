"""Local grouping for the sidebar, reports and automatic fusion suggestions."""

from isotome_core.patient_identity import can_link_patient_across_studies, is_linkable_uid


def study_owner(series):
    """Neither a name nor a number without an issuer proves a cross-study match."""
    study = (("study", series.study_instance_uid) if is_linkable_uid(series.study_instance_uid)
             else ("series", series.series_instance_uid))
    patient = (series.patient_id_issuer, series.patient_id, series.patient_name)
    scope = series.patient_id_scope
    if scope is None:
        patient += (("incomplete", series.series_instance_uid),)
    elif scope:
        patient += (scope,)
    if study[0] != "study" or not can_link_patient_across_studies(
            series.patient_id, series.patient_id_issuer, scope):
        patient += (study,)
    return patient, study
