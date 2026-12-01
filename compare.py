import argparse
import csv
import os
import statistics
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from check_invariants import check_step
from run import indicators
from simulation.config import load_config, save_config
from simulation.indicators import indicator_figure, parameter_figure
from simulation.model import StoreModel
from simulation.visualization import show_store, snapshot_figure
from variants import (AISLE_WIDTHS, PARAMETERS, RESOURCE_POSITIONS, SHELF_ROWS, generate,
					  reference_values)

MAX_DURATION = 3600.0
SEEDS = 5
TIMES = (30.0, 130.0, 250.0)
INDICATORS = {
	"contacts_per_client": ("contacts per client", "contacts"),
	"contact_rate": ("contact frequency", "contacts/s"),
	"intensity_mean": ("mean contact intensity", "cm"),
	"local_density_max": ("highest local density", "clients/m²"),
	"time_in_store_mean": ("mean time in the store", "s"),
	"checkout_wait_mean": ("mean checkout wait", "s"),
}
COLUMNS = ("variant", "parameter", "value", "seed", "clients", "exited", "not_exited", "duration",
		   "without_product", "contacts_per_client", "contact_rate", "intensity_mean",
		   "intensity_max", "max_overlap", "local_density_mean", "local_density_max",
		   "present_max", "time_in_store_mean", "checkout_wait_mean", "errors")
MAXIMA = ("intensity_max", "max_overlap", "local_density_max", "present_max", "errors", "not_exited")


def simulate(job):
	name, parameter, value, path, seed, max_duration, folder, times = job
	model = StoreModel(path, rng=seed)
	initial_stocks = dict(model.stocks)
	errors = len(check_step(model, initial_stocks))
	while model.running and model.current_time < max_duration:
		model.step()
		errors += len(check_step(model, initial_stocks))

	s = {key: np.asarray(values, dtype=float) for key, values in model.series.items()}
	durations, contacts, waits = indicators(model)
	occupied = s["present"] > 0
	pairs = s["overlapping_pairs"].sum()
	row = {
		"variant": name, "parameter": parameter, "value": value, "seed": seed,
		"clients": model.total_clients, "exited": len(model.exited_clients),
		"not_exited": model.total_clients - len(model.exited_clients),
		"duration": round(model.current_time, 1),
		"without_product": sum(1 for c in model.clients if not c.items),
		"contacts_per_client": round(statistics.mean(contacts), 2),
		"contact_rate": round(s["new_contacts"].sum() / model.current_time, 3),
		"intensity_mean": round(100 * s["total_intensity"].sum() / pairs, 2) if pairs else 0.0,
		"intensity_max": round(100 * s["max_intensity"].max(), 2),
		"max_overlap": round(100 * model.max_overlap, 2),
		"local_density_mean": round(s["local_density"][occupied].mean(), 3) if occupied.any() else 0.0,
		"local_density_max": round(s["local_density"].max(), 3),
		"present_max": int(s["present"].max()),
		"time_in_store_mean": round(statistics.mean(durations), 1) if durations else 0.0,
		"checkout_wait_mean": round(statistics.mean(waits), 1) if waits else 0.0,
		"errors": errors,
	}
	if seed == 1:
		folder = Path(folder)
		model.save_series(folder / "series" / f"{name}.csv")
		figures = folder / "figures" / name
		figures.mkdir(parents=True, exist_ok=True)
		show_store(model.config, output=figures / "layout.png")
		peak = float(s["time"][int(np.argmax(s["local_density"]))])
		for suffix, fig in (("indicators", indicator_figure(model)),
							("snapshots", snapshot_figure(model, sorted({*times, round(peak, 1)})))):
			fig.savefig(figures / f"{suffix}.png", dpi=120, bbox_inches="tight")
			plt.close(fig)
	return row


def summarize(rows):
	grouped = {}
	for row in rows:
		grouped.setdefault(row["variant"], []).append(row)
	result = []
	for name, group in grouped.items():
		row = {key: group[0][key] for key in ("variant", "parameter", "value")}
		row["seeds"] = len(group)
		for column in COLUMNS[4:]:
			values = [r[column] for r in group]
			if column in MAXIMA:
				row[column] = max(values)
			else:
				row[column] = round(statistics.mean(values), 3)
				row[f"{column}_std"] = round(statistics.pstdev(values), 3)
		result.append(row)
	return result


def write_csv(rows, path):
	path.parent.mkdir(parents=True, exist_ok=True)
	fields = list(dict.fromkeys(key for row in rows for key in row))
	with open(path, "w", newline="", encoding="utf-8") as f:
		writer = csv.DictWriter(f, fieldnames=fields)
		writer.writeheader()
		writer.writerows(rows)
	print(f"Results saved: {path}")


def comparison_figures(rows, reference, folder, base_config):
	text = (f"base config “{base_config['name']}” · one parameter changed at a time · "
			f"{base_config['client_flow']['count']} clients, one every "
			f"{base_config['client_flow']['interval']:g} s · reference value marked by the dashed line")
	for parameter, (label, unit) in PARAMETERS.items():
		runs = [r for r in rows if r["parameter"] == parameter or r["variant"] == "reference"]
		values = sorted({r["value"] if r["variant"] != "reference" else reference[parameter]
						 for r in runs}, key=lambda v: (isinstance(v, str), v))
		if parameter == "resource_position":
			values = ["reference"] + [v for v in RESOURCE_POSITIONS if v in values]
		for key, (indicator, indicator_unit) in INDICATORS.items():
			samples = [[r[key] for r in runs
						if (r["value"] if r["variant"] != "reference" else reference[parameter]) == v]
					   for v in values]
			numeric = all(isinstance(v, (int, float)) for v in values)
			x = values if numeric else list(range(len(values)))
			ref = reference[parameter] if numeric else values.index("reference")
			fig = parameter_figure(label, unit, x, samples, indicator, indicator_unit,
								   reference=ref, parameters=text)
			if not numeric:
				ax = fig.axes[0]
				ax.set_xticks(x, values)
				ax.set_xlabel(label)
			path = folder / "figures" / "comparison" / f"{parameter}_{key}.png"
			path.parent.mkdir(parents=True, exist_ok=True)
			fig.savefig(path, dpi=120, bbox_inches="tight")
			plt.close(fig)
	print(f"Comparison figures saved: {folder / 'figures' / 'comparison'}")


def print_table(means):
	headers = ("variant", "contacts/client", "contacts/s", "intensity (cm)", "max local density",
			   "time in store (s)", "checkout wait (s)", "not exited", "errors")
	print("| " + " | ".join(headers) + " |")
	print("|" + "---|" * len(headers))
	for r in means:
		cells = (r["variant"],
				 f"{r['contacts_per_client']:.2f} ± {r['contacts_per_client_std']:.2f}",
				 f"{r['contact_rate']:.2f} ± {r['contact_rate_std']:.2f}",
				 f"{r['intensity_mean']:.1f} ± {r['intensity_mean_std']:.1f}",
				 f"{r['local_density_max']:.2f}",
				 f"{r['time_in_store_mean']:.1f} ± {r['time_in_store_mean_std']:.1f}",
				 f"{r['checkout_wait_mean']:.1f} ± {r['checkout_wait_mean_std']:.1f}",
				 f"{r['not_exited']}", f"{r['errors']}")
		print("| " + " | ".join(cells) + " |")


def main():
	parser = argparse.ArgumentParser(
		description="Generates the variants of the reference (aisle width, shelf rows, position "
					"of the limited resource), simulates each of them and the reference with "
					"several seeds (invariants checked at every step), and stores the results "
					"and the figures.")
	parser.add_argument("config", nargs="?", default="configs/reference.json",
						help="reference config (default: configs/reference.json)")
	parser.add_argument("--aisle-widths", type=float, nargs="*", default=AISLE_WIDTHS)
	parser.add_argument("--shelf-rows", type=int, nargs="*", default=SHELF_ROWS)
	parser.add_argument("--positions", nargs="*", default=list(RESOURCE_POSITIONS),
						choices=list(RESOURCE_POSITIONS))
	parser.add_argument("--seeds", type=int, default=SEEDS, help="number of seeds per config")
	parser.add_argument("--times", type=float, nargs="+", default=TIMES,
						help="times of the snapshots, in s (the most crowded time is added)")
	parser.add_argument("--max-duration", type=float, default=MAX_DURATION,
						help=f"simulated time limit in s (default: {MAX_DURATION:.0f})")
	parser.add_argument("--jobs", type=int, default=os.cpu_count(), help="parallel simulations")
	parser.add_argument("--variants", default="configs/variants", help="folder of the variants")
	parser.add_argument("--output", default="results/m4", help="folder of the results")
	args = parser.parse_args()

	configs = [("reference", "reference", "reference", args.config)]
	for parameter, value, name, config in generate(args.config, args.aisle_widths,
													 args.shelf_rows, args.positions):
		path = Path(args.variants) / f"{name}.json"
		save_config(config, path)
		configs.append((name, parameter, value, str(path)))

	output = Path(args.output)
	jobs = [(name, parameter, value, path, seed, args.max_duration, output, args.times)
			for name, parameter, value, path in configs for seed in range(1, args.seeds + 1)]
	rows = []
	with ProcessPoolExecutor(max_workers=args.jobs) as pool:
		for row in pool.map(simulate, jobs):
			rows.append(row)
			print(f"{row['variant']}, seed {row['seed']}: {row['exited']}/{row['clients']} left in "
				  f"{row['duration']} s, {row['contacts_per_client']} contacts/client, "
				  f"{row['errors']} invariant error(s)", flush=True)

	write_csv(rows, output / "runs.csv")
	means = summarize(rows)
	write_csv(means, output / "means.csv")
	comparison_figures(rows, reference_values(args.config), output, load_config(args.config))
	print_table(means)


if __name__ == "__main__":
	main()
