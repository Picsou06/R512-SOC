import argparse
import sys
from collections import Counter

import numpy as np

from simulation.config import obstacles_of
from simulation.model import StoreModel

MAX_DURATION = 3600.0
MAX_PRINTED = 10
# Penetrations (into an obstacle or another client) below this depth are rounding, in m.
GEOMETRY_TOLERANCE = 0.01


def rectangles(model):
	"""Exact obstacles of the config, as (name, x0, y0, x1, y1): the model only sees them
	through the balls that cover them, so the check measures against the real rectangles."""
	return [(name, z["x"], z["y"], z["x"] + z["width"], z["y"] + z["height"])
			for name, z in obstacles_of(model.config)]


def measure_geometry(model, rects, measures):
	"""Updates `measures` with the overlaps between clients and the penetrations into an
	obstacle or out of the store, at the current time (after the position correction)."""
	present = model.present_clients
	if not present:
		return
	t = model.current_time
	store = model.config["store"]
	positions = np.array([c.position for c in present])
	radii = np.array([c.profile["radius"] for c in present])

	if len(present) > 1:
		offsets = positions[:, None] - positions[None, :]
		overlaps = np.triu(radii[:, None] + radii[None, :] - np.hypot(offsets[..., 0], offsets[..., 1]), k=1)
		deepest = float(overlaps.max())
		if deepest > measures["client_overlap"][0]:
			measures["client_overlap"] = (deepest, t)
		measures["overlap_pairs"] += int((overlaps > GEOMETRY_TOLERANCE).sum())

	for name, x0, y0, x1, y1 in rects:
		dx = np.maximum.reduce([x0 - positions[:, 0], np.zeros(len(present)), positions[:, 0] - x1])
		dy = np.maximum.reduce([y0 - positions[:, 1], np.zeros(len(present)), positions[:, 1] - y1])
		depths = radii - np.hypot(dx, dy)
		i = int(np.argmax(depths))
		if depths[i] > measures["obstacle"][0]:
			measures["obstacle"] = (float(depths[i]), t, f"{present[i].identifier} in {name}")
		measures["in_obstacle"] += int((depths > GEOMETRY_TOLERANCE).sum())

	outside = np.maximum.reduce([radii - positions[:, 0], positions[:, 0] + radii - store["width"],
								 radii - positions[:, 1], positions[:, 1] + radii - store["height"]])
	i = int(np.argmax(outside))
	if outside[i] > measures["outside"][0]:
		measures["outside"] = (float(outside[i]), t, present[i].identifier)
	measures["out_of_store"] += int((outside > GEOMETRY_TOLERANCE).sum())


def check_step(model, initial_stocks):
	"""Errors at the current time: stocks, clients per checkout, checkouts per client."""
	errors = []
	t = model.current_time

	taken = Counter()
	for client in model.clients:
		taken.update(client.basket)
	for product, stock in model.stocks.items():
		if stock < 0:
			errors.append(f"{t:.1f} s: stock of {product} is {stock}")
		if stock + taken[product] != initial_stocks[product]:
			errors.append(f"{t:.1f} s: {product}: {stock} left + {taken[product]} taken "
						  f"!= {initial_stocks[product]} at start")

	# One checkout per client: a client is in at most one list (heading or queue) of one
	# checkout, and it is the checkout it chose.
	places = Counter()
	for checkout in model.queues:
		for client in model.heading[checkout] + model.queues[checkout]:
			places[client] += 1
			if client.checkout != checkout:
				errors.append(f"{t:.1f} s: {client.identifier} is in the line of {checkout} "
							  f"but chose {client.checkout}")
	for client, count in places.items():
		if count > 1:
			errors.append(f"{t:.1f} s: {client.identifier} is in {count} lines")
	for client in model.present_clients:
		in_line = client.state in ("to_checkout", "queuing", "paying")
		if in_line and places[client] != 1:
			errors.append(f"{t:.1f} s: {client.identifier} ({client.state}) is in "
						  f"{places[client]} lines")
		if not in_line and places[client]:
			errors.append(f"{t:.1f} s: {client.identifier} ({client.state}) is still in a line")

	# One client per checkout: at most one client pays, and it is the first of the line.
	paying = Counter(c.checkout for c in model.present_clients if c.state == "paying")
	for checkout, count in paying.items():
		if count > 1:
			errors.append(f"{t:.1f} s: {checkout} serves {count} clients")
		elif model.queues[checkout][0].state != "paying":
			errors.append(f"{t:.1f} s: {checkout}: the paying client is not the first of the line")

	# No client lost: waiting outside + present + exited = expected.
	counted = len(model.pending) + len(model.clients)
	if counted != model.total_clients:
		errors.append(f"{t:.1f} s: {counted} clients counted, {model.total_clients} expected")
	return errors


def run(config, seed, max_duration):
	model = StoreModel(config, rng=seed)
	initial_stocks = dict(model.stocks)
	rects = rectangles(model)
	measures = {"client_overlap": (0.0, 0.0), "overlap_pairs": 0,
				"obstacle": (0.0, 0.0, ""), "in_obstacle": 0,
				"outside": (0.0, 0.0, ""), "out_of_store": 0}
	errors = check_step(model, initial_stocks)
	while model.running and model.current_time < max_duration:
		model.step()
		errors += check_step(model, initial_stocks)
		measure_geometry(model, rects, measures)

	exited = len(model.exited_clients)
	if exited != model.total_clients:
		errors.append(f"{model.total_clients - exited} clients did not leave "
					  f"after {model.current_time:.1f} s")

	served = Counter(client for _, _, client, event in model.checkout_log if event == "served")
	buyers = [c for c in model.clients if c.items]
	for client in buyers:
		if served[client.identifier] != 1:
			errors.append(f"{client.identifier} paid {served[client.identifier]} times")
	for client in model.clients:
		if not client.items and served[client.identifier]:
			errors.append(f"{client.identifier} paid without any item")

	out = sum(1 for c in model.clients for _, e in c.log if e == "out_of_stock")
	stocks = ", ".join(f"{p} {initial_stocks[p]} -> {s}" for p, s in model.stocks.items())
	print(f"{config} (seed {seed}): {exited}/{model.total_clients} clients left "
		  f"in {model.current_time:.1f} s")
	print(f"  stocks: {stocks}")
	print(f"  {len(buyers)} clients paid, {out} products missing, "
		  f"{model.total_clients - len(buyers)} clients left without buying")
	overlap, t = measures["client_overlap"]
	print(f"  overlap between clients after correction: max {overlap * 100:.2f} cm at {t:.1f} s, "
		  f"{measures['overlap_pairs']} pair-steps above {GEOMETRY_TOLERANCE * 100:.0f} cm")
	depth, t, where = measures["obstacle"]
	print(f"  penetration into an obstacle: max {max(depth, 0) * 100:.2f} cm"
		  + (f" at {t:.1f} s ({where})" if depth > 0 else "")
		  + f", {measures['in_obstacle']} client-steps above {GEOMETRY_TOLERANCE * 100:.0f} cm")
	depth, t, who = measures["outside"]
	print(f"  out of the store: max {max(depth, 0) * 100:.2f} cm"
		  + (f" at {t:.1f} s ({who})" if depth > 0 else "")
		  + f", {measures['out_of_store']} client-steps above {GEOMETRY_TOLERANCE * 100:.0f} cm")
	print(f"  {len(errors)} error(s)")
	for error in errors[:MAX_PRINTED]:
		print(f"    {error}")
	return not errors


def main():
	parser = argparse.ArgumentParser(
		description="Checks the invariants of a full simulation: stock never negative, one "
					"checkout per client, one client per checkout, all clients leave, and "
					"measures the overlaps between clients and the penetrations into obstacles.")
	parser.add_argument("configs", nargs="*", default=["configs/reference.json"],
						help="configs to simulate (default: configs/reference.json)")
	parser.add_argument("--seeds", type=int, default=1, help="number of seeds per config")
	parser.add_argument("--first-seed", type=int, default=1, help="first seed (default: 1)")
	parser.add_argument("--max-duration", type=float, default=MAX_DURATION,
						help=f"simulated time limit in s (default: {MAX_DURATION:.0f})")
	args = parser.parse_args()

	results = [run(config, seed, args.max_duration)
			   for config in args.configs
			   for seed in range(args.first_seed, args.first_seed + args.seeds)]
	print(f"{sum(results)}/{len(results)} simulations without error")
	sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
	main()
