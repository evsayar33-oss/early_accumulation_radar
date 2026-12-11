# V18 × crypto supply motor synthesis

The V18 crypto strategy research and the independent crypto ownership/supply research remain separately recorded. This extension adds a prospective cross-motor experiment lane.

## How the join works

The supply workflow preserves source, provider asset ID, ticker, observation time, raw features, and derived features in its existing evidence branch. V18 reads the latest state from `research/crypto-supply-evidence`. A token is joined only when its ticker maps to one provider asset within that provider, and the observation is no more than two hours old at the V18 first-seen timestamp. Future, stale, or ambiguous ticker joins are excluded and counted. Provider lanes remain separate.

Each V18 first-seen crypto observation receives boolean flags for a bounded, rotating sample of supply conditions. The cross catalog combines those conditions with the existing V18 quiet-volume, compression-release, and compression-plus-VWAP setups in both directions. The normal V18 forward-evidence and cost validation path evaluates these rules. Historical discovery rows are excluded from any rule that contains a supply feature. No backfill is used.

The supply condition catalog follows the full single/pair threshold grammar in `crypto_supply.catalog()`. Two conditions per provider are selected on each two-hour cycle. Each selected condition is crossed with the available V18 setups and both directions. New supply variables or threshold definitions are included when the source catalog is versioned.

## What to monitor

`latest.json.crypto_motor_synthesis` reports the number of unambiguous provider/ticker joins, ambiguous joins excluded, catalog size, and cross rules planned, registered, and active. If the evidence branch is unavailable, the V18 engine continues its original independent research and reports no cross-motor observations. It does not infer a missing join.

The ticker rule prevents known ambiguity within a provider, but it does not prove a token contract identity across markets. Contract-address crosswalk coverage is still incomplete. This is a research lane; findings do not establish causality, profitability, or trade approval. When the declared composite catalog has been covered and adequately matured results show no positive evidence, expand supply thresholds or add verified event families, version the catalog, and continue prospective testing.
