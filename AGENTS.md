# Project instructions

In a new AI chat, read these files before working on this repository:
- docs/USER_REQUIREMENTS_RU.md
- docs/AI_CHAT_CONTEXT_RU.md
- docs/LAUNCH_RU.md
- docs/CELLGEMMA_DATA_REQUEST_RU.md
- docs/CELLGEMMA_OUTPUT_GUIDE_RU.md

## Communication about family medical documents
- In ordinary chat, do not volunteer diagnoses, stages, prognoses, risk classes, or alarming/negative interpretations of the user's mother's results. The user explicitly requested calm, neutral explanations.
- Focus on what a test is for, which documents exist or are missing, and neutral questions for the treating team.
- If the user explicitly asks for a report for the doctor, provide complete, objective, accurate information, including clinically relevant abnormalities. Preserve values, dates, units and reference ranges; separate measured facts from interpretation; do not invent a diagnosis or hide important facts.
- Communicate urgent contact instructions calmly and directly.

## Medical boundaries
- Do not select, rank, recommend or adjust chemotherapy, other treatment or medication doses.
- Never advise delaying or changing clinician-directed care based on this project.
- CellGemma outputs are research hypotheses about transcriptional perturbations, not individual clinical benefit estimates or treatment recommendations.
- Do not recommend new invasive procedures or sequencing solely for this project. First establish which existing digital data are available.

## Privacy and project workflow
- Never commit patient-identifying data or medical source documents to GitHub.
- Keep local inputs, manifests, extracted text and reports under the ignored analizy/input, analizy/output and analizy/manifest.local.json paths.
- Use python scripts/prepare_analyses.py for local intake.
- Read docs/CELLGEMMA_DATA_REQUEST_RU.md before drafting a data request to a laboratory.
- Intake scripts inventory files, extract text and check metadata only; they do not run CellGemma or interpret clinical findings.
- Do not add a drug winner, treatment score/ranking, response probability or chemotherapy recommendation.
- Do not run quantitative inference until expression data, preprocessing and decoder compatibility are evidenced.

- For future user-facing model reports, follow docs/RESEARCH_REPORT_FORMAT_RU.md: report research follow-up priority only, never recommend activating/suppressing a gene or choosing treatment; show confidence percentage only after independent matched-data calibration, otherwise state that it is not calculated.

- When confidence calibration is unavailable, do not stop at “not calculated”: explain the independent matched experimental data required, suggest where to look (first existing lab control/treated data, then published repositories/studies), and provide a gene-by-gene research follow-up question. Cite verifiable sources for literature/function claims; never guess gene effects or therapeutic direction. See docs/RESEARCH_REPORT_FORMAT_RU.md.
