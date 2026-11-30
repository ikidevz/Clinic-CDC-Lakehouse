"""Script 05: build silver from unprocessed bronze files (dedupe, drift gate, rules, masking, parent check, identity resolution). Stops with exit code 2 when B-05 finds an unapproved column."""

from __future__ import annotations

from ..runner import Ctx
from ..transform.silver import SilverBuilder


def main(ctx: Ctx) -> str:
    replay = ctx.s.run_date != "auto"
    b = SilverBuilder(ctx)
    st = b.build(replay=replay)
    n = ctx.s.names
    for t, rows in st.written.items():
        spec_scope = {
            "patient": "patient",
            "patient_identity_map": "patient",
            "patient_version": "patient",
            "appointment": "scheduling",
            "appointment_status_history": "scheduling",
            "provider": "scheduling",
            "branch": "scheduling",
            "encounter": "clinical",
            "prescription": "clinical",
            "lab_order": "clinical",
            "lab_result": "clinical",
            "diagnosis_code": "reference",
        }[t]
        ctx.lineage(f"{n.silver_db(spec_scope)}.{t}",
                    [f"{n.bronze_db()}.*"], rows)
    ctx.counts.update(
        {
            "rows_written": sum(st.written.values()),
            "rejected": sum(st.rejected.values()),
            "held": sum(st.held.values()),
            "released": sum(st.released.values()),
            "duplicates": st.duplicates,
        }
    )
    if st.files == 0:
        return "Silver is up to date: no unprocessed bronze files."
    return (
        f"Silver built: {sum(st.written.values()):,} rows written from {st.events:,} events in {st.files} files "
        f"({st.duplicates:,} duplicate events collapsed, {sum(st.rejected.values())} rejected, "
        f"{sum(st.held.values())} held, {sum(st.released.values())} released)."
    )
