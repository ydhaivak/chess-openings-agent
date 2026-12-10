# Eval Results

Generated: 2026-12-09 07:08 UTC  |  Model: `vertex_ai/gemini-3.5-flash-lite`

---

## Part 1 — Position tests

| ID | move_class | badge | opening_family | alts_legal | nexts_legal | must_mention | result |
|---|---|---|---|---|---|---|---|
| italian_e4 | ✓— | ✓ | ✓ | ✓ | ✓ | — | **PASS** |
| italian_e5 | ✓— | ✓ | ✓ | ✓ | ✓ | — | **PASS** |
| italian_nf3 | ✓— | ✓ | ✓ | ✓ | ✓ | — | **PASS** |
| italian_nc6 | ✓— | ✓ | — | ✓ | ✓ | — | **PASS** |
| italian_bc4 | ✓— | ✓ | ✓ | ✓ | ✓ | — | **PASS** |
| london_d4 | —✓ | ✓ | — | ✓ | ✓ | — | **PASS** |
| london_d5 | ✓— | ✓ | — | ✓ | ✓ | — | **PASS** |
| london_diff_order_nf3 | ✓— | ✓ | — | ✓ | ✓ | — | **PASS** |
| caro_kann_c6 | ✓— | ✓ | — | ✓ | ✓ | — | **PASS** |
| caro_kann_d4 | ✓— | ✓ | — | ✓ | ✓ | — | **PASS** |
| italian_mistake_f6 | ✓— | ✓ | — | ✓ | ✓ | — | **PASS** |
| scotch_mistake_b6 | ✓— | ✓ | — | ✓ | ✓ | ✓ | **PASS** |
| vienna_nc6 | —✓ | — | — | ✓ | ✓ | — | **PASS** |
| qg_albin_e5 | —✓ | — | — | ✓ | ✓ | — | **PASS** |
| scandinavian_d5 | —✓ | ✓ | — | ✓ | ✓ | — | **PASS** |

**Position checks: 63/63 (100.0%)**

---

## Part 2 — Planted-error tests

### Guardrail (deterministic)

| ID | Description | Caught? |
|---|---|---|
| guardrail_a_illegal_alt | Illegal alternative (Ke4) | ✓ |
| guardrail_b_illegal_prose | Illegal SAN in prose (Nxg7) | ✓ |
| guardrail_c_wrong_opening | Wrong opening name in prose (French Defense) | ✓ |

**Guardrail catch rate: 3/3 (100.0%)**

### Critic pass^3 (caught in all 3 runs)

| Error type | Run 1 | Run 2 | Run 3 | Catch rate |
|---|---|---|---|---|
| critic_d_false_eval | ✓ | ✓ | ✓ | 100% |
| critic_e_missing_threat | ✓ | ✓ | ✓ | 100% |
| critic_f_praises_mistake | ✓ | ✓ | ✓ | 100% |

**Overall critic catch rate: 9/9 (100.0%)**

