---
paths:
  - "src/contrato_lens/analysis/schema.py"
  - "src/contrato_lens/analysis/prompts.py"
  - "src/contrato_lens/analysis/validation.py"
---

# Changing what the model returns

- A new field touches: `schema.py` (type, label), `prompts.py` (criterion), `validation.py` (support check and `FIELD_TERMS`), `data/playbook.yaml` (threshold), `web/static/correction.js` (`propLabels`), and the eval dataset.
- Give every enum `not_stated`; add `other` with a detail property when the list is not exhaustive, and `unclear` when the text can be ambiguous.
- Set `retryable=True` only if rereading the same text could fix the problem. Put instructions for the model in `hint`; people read `message`.
- System prompts are constants. Interpolating per-request data breaks the prompt cache.
