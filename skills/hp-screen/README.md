# HP-Screen Skill: High-Pressure Literature Screening

## Purpose
Classify a parsed paper as high-pressure related and determine if it contains structure prediction results.

## Input
Structured JSON from `parse_pdf` — contains title, abstract, sections, tables.

## Prompt Template

```
You are a condensed matter physics expert specializing in high-pressure research.
Given the following parsed paper content, determine:

1. Is this paper related to high-pressure physics/chemistry (pressures > 1 GPa)?
2. Does it report or predict new crystal structures under high pressure?
3. What computational/experimental methods are used?

Paper content:
---
Title: {title}
Abstract: {abstract}
Key sections (truncated): {sections_text}
---

Respond in EXACTLY this JSON format, no other text:
{{
  "is_high_pressure": true/false,
  "pressure_range_GPa": [min, max] or null,
  "is_structure_prediction": true/false,
  "is_experimental_structure": true/false,
  "methods": ["CALYPSO", "USPEX", "AIRSS", "XRD", "DAC", ...] or [],
  "system": "chemical system, e.g. La-H, C, H-S" or null,
  "confidence": 0.0-1.0,
  "properties_tags": {{
    "reports_Tc": true/false,
    "reports_phonon": true/false,
    "reports_enthalpy": true/false,
    "reports_band_structure": true/false,
    "reports_EOS": true/false
  }},
  "reasoning": "one sentence explaining your classification"
}}
```

## Output Schema
```json
{
  "is_high_pressure": bool,
  "pressure_range_GPa": [float, float] | null,
  "is_structure_prediction": bool,
  "is_experimental_structure": bool,
  "methods": [str],
  "system": str | null,
  "confidence": float,
  "properties_tags": {
    "reports_Tc": bool,
    "reports_phonon": bool,
    "reports_enthalpy": bool,
    "reports_band_structure": bool,
    "reports_EOS": bool
  },
  "reasoning": str
}
```

## Model Selection
- **Haiku** for bulk screening (cost: ~$0.01-0.03 per paper)
- **Sonnet** for borderline cases (confidence < 0.7 from Haiku)

## Evaluation Targets
- Recall ≥ 95% (don't miss relevant papers)
- Precision ≥ 80% (acceptable false positive rate for downstream filtering)
