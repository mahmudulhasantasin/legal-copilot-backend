"""
Redlined DOCX Generation Service for Advotech Copilot.
Converts Contract Audit findings into a law-firm-grade Word memorandum (.docx)
with word-level inline Track-Changes markup (red strikethrough + green underline),
deal-sheet metadata, executive decision, missing-clause drafts, and advocate seal.
"""

import difflib
import io
import logging
import re
from typing import Any, Dict, List, Optional

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from app.services.ingestion import restore_pii

logger = logging.getLogger(__name__)


def set_cell_background(cell, hex_color: str):
    """Sets background shading color for a docx table cell."""
    tcPr = cell._element.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def _add_word_level_diff_runs(para, original_text: str, proposed_text: str) -> None:
    """
    Renders true word-level inline redlines using difflib.SequenceMatcher:
      - Unchanged tokens: dark slate normal text
      - Deleted tokens: red strikethrough
      - Inserted tokens: emerald bold underline
    """
    orig_tokens = re.findall(r"\S+\s*", original_text)
    prop_tokens = re.findall(r"\S+\s*", proposed_text)
    sm = difflib.SequenceMatcher(None, orig_tokens, prop_tokens)

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            r = para.add_run("".join(orig_tokens[i1:i2]))
            r.font.size = Pt(9.5)
            r.font.color.rgb = RGBColor(30, 41, 59)
        elif tag in ("delete", "replace"):
            del_str = "".join(orig_tokens[i1:i2])
            if del_str:
                r_del = para.add_run(del_str)
                r_del.font.strike = True
                r_del.font.size = Pt(9.5)
                r_del.font.color.rgb = RGBColor(185, 28, 28)
            if tag == "replace":
                ins_str = "".join(prop_tokens[j1:j2])
                if ins_str:
                    r_ins = para.add_run(ins_str)
                    r_ins.font.underline = True
                    r_ins.font.bold = True
                    r_ins.font.size = Pt(9.5)
                    r_ins.font.color.rgb = RGBColor(4, 120, 87)
        elif tag == "insert":
            ins_str = "".join(prop_tokens[j1:j2])
            if ins_str:
                r_ins = para.add_run(ins_str)
                r_ins.font.underline = True
                r_ins.font.bold = True
                r_ins.font.size = Pt(9.5)
                r_ins.font.color.rgb = RGBColor(4, 120, 87)


def build_redlined_docx(
    title: str,
    overall_risk: str,
    risk_score: int,
    executive_summary: str,
    clauses: List[Dict[str, Any]],
    missing_provisions: Optional[List[Dict[str, Any]]] = None,
    stamp_duty_advisory: Optional[str] = None,
    deal_metadata: Optional[Dict[str, Any]] = None,
    executive_decision: Optional[Dict[str, Any]] = None,
    audited_for: str = "CLIENT",
    lawyer_name: Optional[str] = None,
    lawyer_notes: Optional[str] = None,
    is_lawyer_verified: bool = False,
    document_sha256: Optional[str] = None,
    token_map: Optional[Dict[str, str]] = None,
) -> io.BytesIO:
    """
    Builds a chambers-grade Legal Audit & Redline Memorandum (.docx) in memory.
    """
    def _unmask(val: Optional[str]) -> str:
        return restore_pii(val or "", token_map) if token_map else (val or "")

    doc = docx.Document()

    for section in doc.sections:
        section.top_margin = Inches(0.9)
        section.bottom_margin = Inches(0.9)
        section.left_margin = Inches(0.9)
        section.right_margin = Inches(0.9)

    # 1. Confidential Header Banner
    header_para = doc.add_paragraph()
    header_run = header_para.add_run(
        "CONFIDENTIAL LEGAL RISK & REDLINE MEMORANDUM\n"
        "BANGLADESH LAW JURISDICTION"
    )
    header_run.font.size = Pt(8.5)
    header_run.font.bold = True
    header_run.font.color.rgb = RGBColor(100, 116, 139)
    header_para.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    # 2. Title
    doc_title_para = doc.add_paragraph()
    title_run = doc_title_para.add_run(title)
    title_run.font.size = Pt(17)
    title_run.font.bold = True
    title_run.font.color.rgb = RGBColor(24, 34, 53)
    doc_title_para.alignment = WD_ALIGN_PARAGRAPH.LEFT

    # 3. Deal Sheet Metadata Table
    deal = deal_metadata or {}
    meta_rows = [
        ("Contract Type", deal.get("domain_name") or "Commercial Agreement"),
        ("Prepared For (Perspective)", audited_for.upper()),
        ("Party A", _unmask(deal.get("party_a") or "First Party")),
        ("Party B", _unmask(deal.get("party_b") or "Second Party")),
    ]
    if deal.get("contract_value"):
        meta_rows.append(("Contract Value", _unmask(str(deal["contract_value"]))))
    if deal.get("tenure_or_timeline"):
        meta_rows.append(("Term / Timeline", _unmask(str(deal["tenure_or_timeline"]))))
    if deal.get("governing_law"):
        meta_rows.append(("Governing Law", _unmask(str(deal["governing_law"]))))
    if document_sha256:
        meta_rows.append(("Document SHA-256", document_sha256))

    meta_table = doc.add_table(rows=len(meta_rows), cols=2)
    meta_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    meta_table.autofit = False
    for r_idx, (k, v) in enumerate(meta_rows):
        c0 = meta_table.cell(r_idx, 0)
        c1 = meta_table.cell(r_idx, 1)
        set_cell_background(c0, "F8FAFC")
        set_cell_background(c1, "FFFFFF")
        p0 = c0.paragraphs[0]
        r0 = p0.add_run(k)
        r0.font.size = Pt(8.5)
        r0.font.bold = True
        r0.font.color.rgb = RGBColor(71, 85, 105)
        p1 = c1.paragraphs[0]
        r1 = p1.add_run(str(v))
        r1.font.size = Pt(9)
        r1.font.color.rgb = RGBColor(15, 23, 42)

    doc.add_paragraph()

    # 4. Risk Posture & Verification Summary Table
    summary_table = doc.add_table(rows=2, cols=3)
    summary_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    summary_table.autofit = False

    labels = ["EXECUTION POSTURE", "WEIGHTED RISK INDEX", "VERIFICATION STATUS"]
    for i, label in enumerate(labels):
        cell = summary_table.cell(0, i)
        set_cell_background(cell, "F1F5F9")
        p = cell.paragraphs[0]
        r = p.add_run(label)
        r.font.size = Pt(8)
        r.font.bold = True
        r.font.color.rgb = RGBColor(100, 116, 139)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    dec = executive_decision or {}
    decision_label = str(dec.get("decision") or (
        "DO NOT SIGN AS DRAFTED" if overall_risk.upper() in ("HIGH", "CRITICAL")
        else ("SIGN WITH AMENDMENTS" if overall_risk.upper() in ("MODERATE", "MEDIUM") else "READY TO SIGN")
    )).replace("_", " ")

    risk_color = (
        RGBColor(185, 28, 28) if overall_risk.upper() in ("HIGH", "CRITICAL")
        else (RGBColor(180, 83, 9) if overall_risk.upper() in ("MODERATE", "MEDIUM") else RGBColor(4, 120, 87))
    )
    val_cells = [
        (decision_label, risk_color),
        (f"{risk_score} / 100 ({overall_risk.upper()})", RGBColor(15, 23, 42)),
        (
            f"ADVOCATE VERIFIED ({lawyer_name})" if (is_lawyer_verified and lawyer_name) else "AUTOMATED LEGAL REVIEW",
            RGBColor(4, 120, 87) if is_lawyer_verified else RGBColor(30, 64, 175),
        ),
    ]
    for i, (val, color) in enumerate(val_cells):
        cell = summary_table.cell(1, i)
        set_cell_background(cell, "FFFFFF")
        p = cell.paragraphs[0]
        r = p.add_run(val)
        r.font.size = Pt(10)
        r.font.bold = True
        r.font.color.rgb = color
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_paragraph()

    # 5. Executive Decision & Counsel Summary
    if executive_summary or dec.get("bottom_line"):
        h1 = doc.add_heading(level=1)
        h1_run = h1.add_run("1. Executive Counsel Assessment")
        h1_run.font.size = Pt(13)
        h1_run.font.color.rgb = RGBColor(24, 43, 73)

        if dec.get("bottom_line"):
            bl_p = doc.add_paragraph()
            bl_r = bl_p.add_run(f"Recommendation: {dec['bottom_line']}")
            bl_r.font.bold = True
            bl_r.font.size = Pt(10)
            bl_r.font.color.rgb = RGBColor(15, 23, 42)

        if dec.get("top_issues"):
            for ti in dec["top_issues"]:
                tp = doc.add_paragraph(style="List Bullet")
                tr = tp.add_run(str(ti))
                tr.font.size = Pt(9.5)
                tr.font.color.rgb = RGBColor(51, 65, 85)

        if executive_summary:
            exec_p = doc.add_paragraph()
            exec_p.paragraph_format.space_before = Pt(4)
            exec_p.paragraph_format.space_after = Pt(10)
            exec_run = exec_p.add_run(executive_summary)
            exec_run.font.size = Pt(9.5)
            exec_run.font.color.rgb = RGBColor(51, 65, 85)

    # 6. Findings & Inline Redlines (Non-Compliant / Actionable Findings First, Clean Clauses Compact)
    actionable = [c for c in clauses if not c.get("is_compliant") and str(c.get("risk_level", "")).upper() != "COMPLIANT"]
    compliant = [c for c in clauses if c.get("is_compliant") or str(c.get("risk_level", "")).upper() == "COMPLIANT"]

    h2 = doc.add_heading(level=1)
    h2_run = h2.add_run("2. Risk Findings & Targeted Redlines")
    h2_run.font.size = Pt(13)
    h2_run.font.color.rgb = RGBColor(24, 43, 73)

    legend_p = doc.add_paragraph()
    legend_r = legend_p.add_run(
        "Redline Legend: Red Strikethrough = Language to Delete | Green Underline = Proposed Replacement Text."
    )
    legend_r.font.size = Pt(8.5)
    legend_r.font.italic = True
    legend_r.font.color.rgb = RGBColor(100, 116, 139)

    for idx, cl in enumerate(actionable, start=1):
        fid = cl.get("finding_id") or f"F-{idx:02d}"
        clause_num = str(cl.get("clause_number", idx)).replace("§", "").strip()
        clause_title = cl.get("clause_title") or cl.get("title") or f"Clause {clause_num}"
        risk_level = str(cl.get("risk_level", "MODERATE")).upper()
        priority = str(cl.get("priority") or "SHOULD_FIX").replace("_", " ")
        headline = cl.get("issue_headline") or ""
        original_text = _unmask(str(cl.get("original_text") or "").strip())
        redline = _unmask(str(cl.get("proposed_safe_redline") or cl.get("redline_suggestion") or "").strip())
        fallback = _unmask(str(cl.get("fallback_position") or "").strip())
        statute = str(cl.get("statute_reference") or cl.get("statute_citation") or "").strip()
        explanation = _unmask(str(cl.get("legal_explanation") or "").strip())
        impact = _unmask(str(cl.get("commercial_impact") or "").strip())
        guidance = _unmask(str(cl.get("negotiation_guidance") or "").strip())

        cl_head = doc.add_paragraph()
        cl_head.paragraph_format.space_before = Pt(10)
        cl_head.paragraph_format.space_after = Pt(3)

        head_title = f"[{fid}] {clause_num} — {clause_title}"
        if headline:
            head_title += f": {headline}"
        num_run = cl_head.add_run(head_title + " ")
        num_run.font.bold = True
        num_run.font.size = Pt(10.5)
        num_run.font.color.rgb = RGBColor(15, 23, 42)

        tag_run = cl_head.add_run(f"[{risk_level} · {priority}]")
        tag_run.font.bold = True
        tag_run.font.size = Pt(8.5)
        if risk_level in ("HIGH", "CRITICAL"):
            tag_run.font.color.rgb = RGBColor(185, 28, 28)
        else:
            tag_run.font.color.rgb = RGBColor(180, 83, 9)

        if explanation:
            exp_p = doc.add_paragraph()
            exp_p.paragraph_format.left_indent = Inches(0.18)
            exp_p.paragraph_format.space_after = Pt(3)
            er = exp_p.add_run(explanation)
            er.font.size = Pt(9.2)
            er.font.color.rgb = RGBColor(51, 65, 85)

        if impact:
            imp_p = doc.add_paragraph()
            imp_p.paragraph_format.left_indent = Inches(0.18)
            imp_p.paragraph_format.space_after = Pt(3)
            ir_lbl = imp_p.add_run("Commercial Impact: ")
            ir_lbl.font.bold = True
            ir_lbl.font.size = Pt(8.8)
            ir = imp_p.add_run(impact)
            ir.font.size = Pt(8.8)
            ir.font.color.rgb = RGBColor(71, 85, 105)

        if statute:
            st_p = doc.add_paragraph()
            st_p.paragraph_format.left_indent = Inches(0.18)
            st_p.paragraph_format.space_after = Pt(4)
            sr_lbl = st_p.add_run("Legal Basis: ")
            sr_lbl.font.bold = True
            sr_lbl.font.size = Pt(8.8)
            sr = st_p.add_run(statute)
            sr.font.size = Pt(8.8)
            sr.font.color.rgb = RGBColor(30, 64, 175)

        if redline and original_text:
            diff_p = doc.add_paragraph()
            diff_p.paragraph_format.left_indent = Inches(0.22)
            diff_p.paragraph_format.space_after = Pt(4)
            lbl_r = diff_p.add_run("Proposed Amendment (Track Changes): ")
            lbl_r.font.bold = True
            lbl_r.font.size = Pt(8.8)
            lbl_r.font.color.rgb = RGBColor(15, 23, 42)
            _add_word_level_diff_runs(diff_p, original_text, redline)
        elif original_text:
            orig_p = doc.add_paragraph()
            orig_p.paragraph_format.left_indent = Inches(0.22)
            orig_p.paragraph_format.space_after = Pt(4)
            or_r = orig_p.add_run(f'Evidence Quote: "{original_text}"')
            or_r.font.italic = True
            or_r.font.size = Pt(9)
            or_r.font.color.rgb = RGBColor(71, 85, 105)

        if fallback or guidance:
            neg_p = doc.add_paragraph()
            neg_p.paragraph_format.left_indent = Inches(0.22)
            neg_p.paragraph_format.space_after = Pt(6)
            parts = []
            if fallback:
                parts.append(f"Fallback Position: {fallback}")
            if guidance:
                parts.append(f"Negotiation Note: {guidance}")
            nr = neg_p.add_run(" | ".join(parts))
            nr.font.size = Pt(8.5)
            nr.font.color.rgb = RGBColor(71, 85, 105)

    if compliant:
        h_comp = doc.add_heading(level=2)
        hc_r = h_comp.add_run(f"Reviewed Clauses With No Material Issues ({len(compliant)})")
        hc_r.font.size = Pt(11)
        hc_r.font.color.rgb = RGBColor(4, 120, 87)
        for cc in compliant:
            cp = doc.add_paragraph(style="List Bullet")
            cr = cp.add_run(
                f"{cc.get('clause_number', '')} — {cc.get('clause_title', '')}: No material statutory or commercial defect identified."
            )
            cr.font.size = Pt(9)
            cr.font.color.rgb = RGBColor(71, 85, 105)

    # 7. Missing Provisions Gap Analysis + Ready-to-Insert Drafts
    if missing_provisions:
        doc.add_page_break()
        h3 = doc.add_heading(level=1)
        h3_run = h3.add_run("3. Missing Essential Provisions & Draft Clauses")
        h3_run.font.size = Pt(13)
        h3_run.font.color.rgb = RGBColor(24, 43, 73)

        for m in missing_provisions:
            mp = doc.add_paragraph(style="List Bullet")
            mp.paragraph_format.space_after = Pt(3)
            m_title = mp.add_run(f"{m.get('title')} [{m.get('severity', 'MODERATE')}]: ")
            m_title.font.bold = True
            m_title.font.size = Pt(9.5)

            m_desc = mp.add_run(f"{m.get('risk_explanation')} (Reference: {m.get('statutory_reference')})")
            m_desc.font.size = Pt(9.2)
            m_desc.font.color.rgb = RGBColor(71, 85, 105)

            draft = str(m.get("suggested_clause_draft") or "").strip()
            if draft:
                dp = doc.add_paragraph()
                dp.paragraph_format.left_indent = Inches(0.35)
                dp.paragraph_format.space_after = Pt(6)
                dr_lbl = dp.add_run("Suggested Clause Draft: ")
                dr_lbl.font.bold = True
                dr_lbl.font.size = Pt(8.8)
                dr_lbl.font.color.rgb = RGBColor(4, 120, 87)
                dr_txt = dp.add_run(draft)
                dr_txt.font.size = Pt(9)
                dr_txt.font.color.rgb = RGBColor(30, 41, 59)

    # 8. Stamp Duty & Formal Execution Formalities
    if stamp_duty_advisory:
        h4 = doc.add_heading(level=1)
        h4_run = h4.add_run("4. Bangladesh Stamp Duty & Execution Formalities")
        h4_run.font.size = Pt(13)
        h4_run.font.color.rgb = RGBColor(24, 43, 73)

        sd_p = doc.add_paragraph()
        sd_p.paragraph_format.left_indent = Inches(0.2)
        sd_run = sd_p.add_run(stamp_duty_advisory)
        sd_run.font.size = Pt(9.5)
        sd_run.font.color.rgb = RGBColor(51, 65, 85)

    # 9. Advocate Verification Block
    h5 = doc.add_heading(level=1)
    h5_run = h5.add_run("5. Advocate Verification & Sign-Off")
    h5_run.font.size = Pt(13)
    h5_run.font.color.rgb = RGBColor(24, 43, 73)

    seal_p = doc.add_paragraph()
    seal_p.paragraph_format.left_indent = Inches(0.2)
    if is_lawyer_verified and lawyer_name:
        s_run = seal_p.add_run(
            f"Reviewed and verified by Advocate {lawyer_name}.\n"
            f"Advocate Notes: {lawyer_notes or 'Proposed redlines verified under applicable Bangladesh law.'}\n"
            f"Status: VERIFIED"
        )
        s_run.font.size = Pt(9.5)
        s_run.font.bold = True
        s_run.font.color.rgb = RGBColor(4, 120, 87)
    else:
        s_run = seal_p.add_run(
            "Automated pre-execution legal risk memorandum generated by Advotech Copilot.\n"
            "Pending formal review and sign-off by an enrolled Advocate of Bangladesh."
        )
        s_run.font.size = Pt(9)
        s_run.font.italic = True
        s_run.font.color.rgb = RGBColor(100, 116, 139)

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer
