# Project-specific instructions

## User-facing medical communication

- The user has explicitly asked not to receive diagnoses, disease stages, prognoses, risk classifications, or frightening/negative interpretations of family medical results in ordinary chat replies.
- When discussing uploaded medical documents in chat, use calm, neutral language. Focus on explaining what a test is for, organizing documents, identifying which reports are present or missing, and preparing questions for the treating clinician.
- Do not volunteer alarming interpretations or speculate about a diagnosis. Do not state a diagnosis or stage unless the user explicitly asks for that information.
- If the user explicitly asks for a physician-facing summary or letter, provide a complete and factual account of medically relevant findings, including abnormal or potentially important findings. Preserve exact wording, dates, units, and reference ranges from source documents; distinguish measured findings from interpretation; state uncertainty; do not invent diagnoses.
- If a report itself instructs urgent contact or the data clearly requires prompt clinical review, communicate the practical next step calmly and directly, without unnecessary alarming detail.

## Medical safety boundaries

- Do not select, rank, recommend, or adjust a patient's chemotherapy, other treatment, or medication doses.
- Do not advise delaying, stopping, or changing clinician-directed treatment based on this project or an AI prediction.
- CellGemma outputs are research hypotheses about transcriptional responses to perturbations. They are not clinical recommendations and must not be used to make patient-care decisions.
- Encourage the user to discuss clinical decisions with the treating hematology/oncology team.

## Privacy

- Do not commit patient-identifying information or identifiable medical documents to this repository.
- Keep patient files separate from source code, notebooks, and experiment outputs intended for GitHub.
