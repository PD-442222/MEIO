"""Inventory optimization tool using MEIO principles and Google OR-Tools.

This script reads simplified demand and supply data exported from SAP S/4HANA
and computes recommended inventory positioning across a three-echelon network
(factory, distribution center, retail) using a multi-echelon inventory
optimization (MEIO) formulation.

The data format is documented in README.md and demonstrated in
`sap_export_sample.json`.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist
from typing import Dict, Iterable, List, Mapping, MutableMapping, Optional

from ortools.linear_solver import pywraplp


ECHOLONS = ("factory", "dc", "retail")


@dataclass
class ProductRecord:
    """Represents the demand and cost data for a single finished good."""

    material_id: str
    description: str
    demand_mean_per_day: float
    demand_std_dev_per_day: float
    holding_cost_per_unit: Mapping[str, float]
    lead_time_days: Mapping[str, float]
    service_level: float
    capacity: Optional[Mapping[str, Optional[float]]] = None

    def validate(self) -> None:
        """Ensure the record is internally consistent."""
        for echelon in ECHOLONS:
            if echelon not in self.holding_cost_per_unit:
                raise ValueError(
                    f"Missing holding cost for echelon '{echelon}' in {self.material_id}"
                )
            if echelon not in self.lead_time_days:
                raise ValueError(
                    f"Missing lead time for echelon '{echelon}' in {self.material_id}"
                )
            lead_time = self.lead_time_days[echelon]
            if lead_time < 0:
                raise ValueError(
                    f"Lead time for echelon '{echelon}' must be non-negative in {self.material_id}"
                )
        if not (0 < self.service_level < 1):
            raise ValueError(
                f"Service level must be a probability (0,1). Got {self.service_level}"
            )
        if self.demand_mean_per_day < 0 or self.demand_std_dev_per_day < 0:
            raise ValueError("Demand statistics must be non-negative.")


@dataclass
class OptimizationResult:
    material_id: str
    description: str
    inventory_targets: Dict[str, float]
    total_cost: float


class InventoryOptimizer:
    """Builds and solves the multi-echelon inventory optimization model."""

    def __init__(self, products: Iterable[ProductRecord]):
        self.products = list(products)
        if not self.products:
            raise ValueError("At least one product is required for optimization.")

    def solve(self) -> List[OptimizationResult]:
        solver = pywraplp.Solver.CreateSolver("GLOP")
        if solver is None:
            raise RuntimeError("Unable to instantiate GLOP solver from OR-Tools.")

        results: List[OptimizationResult] = []
        for product in self.products:
            product.validate()
            z_value = NormalDist(mu=0, sigma=1).inv_cdf(product.service_level)

            echelon_vars: MutableMapping[str, pywraplp.Variable] = {}
            for echelon in ECHOLONS:
                upper_bound = solver.infinity()
                if product.capacity and echelon in product.capacity:
                    cap = product.capacity[echelon]
                    if cap is not None:
                        upper_bound = cap
                echelon_vars[echelon] = solver.NumVar(
                    0.0,
                    upper_bound,
                    f"{product.material_id}_{echelon}",
                )

            demand_mean = product.demand_mean_per_day
            demand_std = product.demand_std_dev_per_day

            echelon_requirements = self._build_echelon_requirements(
                demand_mean=demand_mean,
                demand_std=demand_std,
                lead_times=product.lead_time_days,
                z_score=z_value,
            )

            # Service level constraints (echelon stock >= coverage requirement).
            solver.Add(echelon_vars["retail"] >= echelon_requirements["retail"])
            solver.Add(
                echelon_vars["dc"] + echelon_vars["retail"]
                >= echelon_requirements["dc"]
            )
            solver.Add(
                echelon_vars["factory"]
                + echelon_vars["dc"]
                + echelon_vars["retail"]
                >= echelon_requirements["factory"]
            )

            # Objective contribution: sum of holding costs at each echelon.
            objective = solver.Objective()
            for echelon, variable in echelon_vars.items():
                objective.SetCoefficient(
                    variable, product.holding_cost_per_unit[echelon]
                )
            objective.SetMinimization()

            status = solver.Solve()
            if status not in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
                raise RuntimeError(
                    f"Solver failed for material {product.material_id}. Status: {status}"
                )

            inventory_targets = {
                echelon: echelon_vars[echelon].solution_value()
                for echelon in ECHOLONS
            }
            total_cost = sum(
                inventory_targets[echelon]
                * product.holding_cost_per_unit[echelon]
                for echelon in ECHOLONS
            )
            results.append(
                OptimizationResult(
                    material_id=product.material_id,
                    description=product.description,
                    inventory_targets=inventory_targets,
                    total_cost=total_cost,
                )
            )

            # Reset solver for the next product by clearing objective coefficients.
            solver.ClearObjective()

        return results

    @staticmethod
    def _build_echelon_requirements(
        *,
        demand_mean: float,
        demand_std: float,
        lead_times: Mapping[str, float],
        z_score: float,
    ) -> Dict[str, float]:
        requirements: Dict[str, float] = {}
        for echelon in ECHOLONS:
            lead_time = lead_times[echelon]
            coverage = demand_mean * lead_time
            safety_stock = z_score * demand_std * math.sqrt(lead_time)
            requirements[echelon] = coverage + safety_stock
        return requirements


def load_products_from_sap_export(path: Path) -> List[ProductRecord]:
    """Load product demand data from a simplified SAP S/4HANA export."""
    with path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)

    products = []
    for entry in payload.get("products", []):
        products.append(
            ProductRecord(
                material_id=entry["material_id"],
                description=entry.get("description", ""),
                demand_mean_per_day=float(entry["demand_mean_per_day"]),
                demand_std_dev_per_day=float(entry["demand_std_dev_per_day"]),
                holding_cost_per_unit=entry["holding_cost_per_unit"],
                lead_time_days=entry["lead_time_days"],
                service_level=float(entry.get("service_level", 0.95)),
                capacity=entry.get("capacity"),
            )
        )
    if not products:
        raise ValueError("No product records found in the SAP export file.")
    return products


def main(argv: Optional[Iterable[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sap-export",
        type=Path,
        required=True,
        help="Path to the SAP S/4HANA JSON export file.",
    )
    args = parser.parse_args(argv)

    products = load_products_from_sap_export(args.sap_export)
    optimizer = InventoryOptimizer(products)
    results = optimizer.solve()

    print("Recommended inventory positioning (units):")
    for result in results:
        print(f"\nMaterial {result.material_id} — {result.description}")
        for echelon in ECHOLONS:
            print(f"  {echelon.capitalize():<8}: {result.inventory_targets[echelon]:.2f}")
        print(f"  Total cost: {result.total_cost:.2f}")


if __name__ == "__main__":
    main()
