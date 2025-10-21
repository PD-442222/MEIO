# Multi-Echelon Inventory Optimizer

This repository contains a simple Python program that demonstrates how SAP S/4HANA demand and supply data can be transformed into inventory positioning recommendations across three echelons:

1. Factory
2. Distribution Center (DC)
3. Retail

The model applies basic Multi-Echelon Inventory Optimization (MEIO) logic and solves the optimization with [Google OR-Tools](https://developers.google.com/optimization).

## Quick start

1. (Optional) Create and activate a Python 3.10+ virtual environment.
2. Install the runtime dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Run the optimizer against the provided sample export file:

   ```bash
   python inventory_optimizer.py --sap-export sap_export_sample.json
   ```

The script prints recommended inventory levels (in units) for each echelon and product, along with the projected total holding cost.

## Data input format

The program expects a JSON file that mimics an SAP S/4HANA extract. Each product record requires:

- `material_id` and optional `description`
- `demand_mean_per_day` and `demand_std_dev_per_day` (units per day)
- `holding_cost_per_unit` for `factory`, `dc`, and `retail`
- `lead_time_days` for each echelon (days)
- optional `service_level` (default 95%)
- optional `capacity` limits per echelon (use `null` to indicate no limit)

Refer to [`sap_export_sample.json`](sap_export_sample.json) for a fully worked example.

## How the model works

For each product, the optimizer:

1. Converts the requested service level to a standard normal z-score.
2. Computes coverage requirements for each echelon (expected demand over the echelon's replenishment lead time plus safety stock based on demand variability).
3. Builds a linear program that minimizes the sum of holding costs subject to satisfying the coverage requirements across the three echelons and honoring any capacity limits.

This structure mirrors a simple MEIO echelon-stock formulation: downstream locations (retail) must cover their own demand, and upstream echelons (DC and factory) hold additional stock to protect the replenishment pipeline.

You can extend this skeleton to ingest real SAP exports (e.g., via OData services or CDS views) and enrich the model with network-specific constraints, service metrics, or SKU segmentation logic.
