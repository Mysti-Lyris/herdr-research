# Research Templates Guide (`v2.3` PI-Owned Research Harness)

Formal files live under `.synapse/research/` and follow:
$$I_t \xrightarrow{\text{Analysis}} \Delta I_t \xrightarrow{\text{Proposal}} \widetilde I_{t+1} \xrightarrow{\text{PI Construction}} I_{t+1}$$

## Immutable vs. Mutable Regions
- **Immutable Formal Ideas (PI ONLY)**: `.synapse/research/ideas/<idea_id>/versions/vNNN.{json,md}`
- **State Update Zone (Cat / Dragon / Fish / PI)**: `.synapse/research/ideas/<idea_id>/annotations/` & `.synapse/research/evidence/EV-*.json`
- **Candidate Evolution Proposals (`DRAFT -> PENDING_PI -> ACCEPTED|REJECTED|DEFERRED`)**: `.synapse/research/proposals/<proposal_id>/`
- **Logical Research Branches (`PROPOSED` by agents; `SELECT|KEEP-ALIVE|EXPERIMENT|PRUNE` by PI ONLY)**: `.synapse/research/branches/<branch_id>.json`
- **Minimum Discriminative Experiments (`MDE`)**: designed to separate two competing branches with falsifiable metrics before resource-heavy `T2` execution.
