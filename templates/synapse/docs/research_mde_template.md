# Minimum Discriminative Experiment (MDE) Card: `<mde_exp_id>`

> Goal: Prefer a lightweight discriminative experiment over subjective debate when >=2 Research Branches look plausible.

- **Parent Idea**: `<idea_id>` (`v<N>`)
- **Competing Branches**: `<branch_A>` vs `<branch_B>`
- **Core Disagreement**: <single exact mechanistic or security assumption where Branch A and Branch B predict opposite outcomes>
- **Execution Tier**: `<T0|T1>` (dispatched cleanly without mutating formal `I_t`)

## Discriminating Predictions
- **If `<branch_A>` holds**: <observable range / threshold>
- **If `<branch_B>` holds**: <disjoint observable range / threshold>
- **Confounds Ruled Out**: <seed control, matched compute/SNR/norm budget>

## Linked Provenance
- **Code Branch & Commit SHA**: `<feat/...>` @ `<SHA>`
- **Resulting Evidence Record**: `EV-XXXX_<mde_exp_id>.json` (positive / negative / inconclusive — NEVER overwrite!)
