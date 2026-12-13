---
doc_id: POL-RND-8
title: Rounding and precision
version: 1
effective: 2026-01-01
owner: Valuation Control (fictional)
synthetic: true
---
# POL-RND-8 Rounding and precision

## POL-RND-8.1
Counterparty values rounded to the nearest {{rounding_unit_usd}} USD can differ from ours by more than the tolerance. Raise these as rounding differences and ask for unrounded values.

## POL-RND-8.2
Rounding differences inside the tolerance in POL-MAT-9.1 are acceptable and are not raised.

## POL-RND-8.3
Use rates and values at the full precision available. Never round before comparing.
