---
name: add-playbook-rule
description: Turn a company contract policy written in prose into a rule in the contrato-lens playbook YAML, with an eval case. Use when someone asks to add, change or translate a policy, clause limit or company standard into the playbook.
---

# Add a playbook rule

1. Find the extracted field and property the policy depends on in `src/contrato_lens/analysis/schema.py`. If none fits, say that the schema needs a new field and follow `.claude/rules/model-output.md`; do not stretch an existing one.
2. Choose the check:
   - A number with a limit: `max` or `min`.
   - A closed list: `one_of`, using the enum values.
   - The clause only has to exist: `required`.
   - It takes reading to decide: `semantic`, with a `question` and mutually exclusive `compliant` and `deviation` criteria. Describe text a reader can point at, not "adequate" or "reasonable".
   Prefer a coded check: it is exact and costs nothing.
3. Set `on_absent` to `finding` only if the policy requires the clause to exist.
4. Add the rule to `src/contrato_lens/data/playbook.yaml` with an uppercase id. Ask who owns the policy if the severity is not given.
5. Add one conforming and one deviating case to `evals/dataset.yaml`. Coded rules go in `rules`; semantic ones in `semantic` and `base_semantic`. Other cases may now trigger the rule: update their labels only after checking that the new result is right.
6. For a semantic rule, add an assessment to each script in `src/contrato_lens/data/demo/`, and update `analysis_answer` in `tests/conftest.py`.
7. Run `uv run pytest` and `uv run python -m evals.run`.
