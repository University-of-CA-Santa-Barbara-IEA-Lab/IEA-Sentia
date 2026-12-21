# Analytic-Ready Table Catalog

This Markdown file is the authoritative catalog for project tables. The analytics sandbox mounts the whole `analytic_ready_tables` directory at the relative sandbox path shown below.

- Catalog path in sandbox: `analytic_ready_tables/README.md`
- Table root in sandbox: `analytic_ready_tables/`
- Selection rule: choose only the smallest set of tables needed for the request.
- Coverage rule: if no table listed here can answer the request, report the missing coverage. Do not search raw data, a vector store, registries, or workflows.

## Available tables

| Table ID | Sandbox path | Description |
| --- | --- | --- |
| `ft1_daily_yield` | `analytic_ready_tables/TP_Analysis/ft1_daily_yield.csv` | Daily FT1 final-test yield by test program and timestamp; use for pass-rate dashboards and time-series analysis. |
| `ft1_weekly_yield` | `analytic_ready_tables/TP_Analysis/ft1_weekly_yield.csv` | Weekly FT1 final-test yield by test program; use for rollups and trend reporting. |
| `ws1_daily_yield` | `analytic_ready_tables/TP_Analysis/ws1_daily_yield.csv` | Daily WS1 wafer-sort yield by test program and timestamp; use for operational monitoring. |
| `ws1_weekly_yield` | `analytic_ready_tables/TP_Analysis/ws1_weekly_yield.csv` | Weekly WS1 wafer-sort yield by test program; use for reporting and comparison. |
| `slt1_daily_yield` | `analytic_ready_tables/TP_Analysis/slt1_daily_yield.csv` | Daily SLT1 yield by test program and timestamp; use for daily yield monitoring and trends. |
| `slt1_weekly_yield` | `analytic_ready_tables/TP_Analysis/slt1_weekly_yield.csv` | Weekly SLT1 yield by test program; use for weekly summaries. |
| `ft5_daily_yield` | `analytic_ready_tables/TP_Analysis/ft5_daily_yield.csv` | Daily FT5 final-test yield by test program and timestamp; use for yield tracking. |
| `ft5_weekly_yield` | `analytic_ready_tables/TP_Analysis/ft5_weekly_yield.csv` | Weekly FT5 final-test yield by test program; use for weekly yield reporting. |
| `ft1_daily_retest_rate` | `analytic_ready_tables/TP_Analysis/ft1_daily_retest_rate.csv` | Daily FT1 retest numerator and denominator by test program; use to calculate retest rates over time. |
| `ws1_daily_retest_rate` | `analytic_ready_tables/TP_Analysis/ws1_daily_retest_rate.csv` | Daily WS1 retest numerator and denominator by test program; use to calculate retest rates over time. |
| `ft1_loadboard_abnormality` | `analytic_ready_tables/TP_Analysis/ft1_loadboard_abnormality.csv` | FT1 loadboard pass counts and total ECID denominators by test program; use for loadboard performance analysis. |
| `ws1_loadboard_abnormality` | `analytic_ready_tables/TP_Analysis/ws1_loadboard_abnormality.csv` | WS1 loadboard pass counts and total ECID denominators by test program; use for loadboard performance analysis. |
| `ft1_lot_test_time` | `analytic_ready_tables/TP_Analysis/ft1_lot_test_time.csv` | FT1 lot-level test time by test program and lot; use for duration and throughput analysis. |
| `ws1_lot_test_time` | `analytic_ready_tables/TP_Analysis/ws1_lot_test_time.csv` | WS1 lot-level test time by test program and lot; use for duration and throughput analysis. |
| `rma_ft5_nonRMA_fablots_softbin_count` | `analytic_ready_tables/RMA/rma_ft5_nonRMA_fablots_softbin_count.csv` | Softbin counts by fablot for non-RMA FT5; use to compare softbin distributions. |
| `rma_slt1_RMA_fablots_softbin_count` | `analytic_ready_tables/RMA/rma_slt1_RMA_fablots_softbin_count.csv` | Softbin counts by fablot for RMA SLT1; use to compare softbin distributions. |
| `rma_slt1_nonRMA_fablots_softbin_count` | `analytic_ready_tables/RMA/rma_slt1_nonRMA_fablots_softbin_count.csv` | Softbin counts by fablot for non-RMA SLT1; use to compare softbin distributions. |
| `rma_ft5_RMA_fablots_softbin_count` | `analytic_ready_tables/RMA/rma_ft5_RMA_fablots_softbin_count.csv` | Softbin counts by fablot for RMA FT5; use to compare softbin distributions. |

## Companion context

- All paths are relative to the sandbox working directory and are read-only source paths.
- Generated tables, summaries, and plots belong under `sentia_agents_artifacts/<session_id>/`, never under `analytic_ready_tables/`.
