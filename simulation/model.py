import csv
import math
from pathlib import Path

import mesa
import numpy as np
from mesa.experimental.continuous_space import ContinuousSpace

from simulation.client import ARRIVAL_DISTANCE, Client
from simulation.config import (DIRECTIONS, ENTRANCE_TYPES, EXIT_TYPES, load_config, obstacles_of,
							   one_way_zones, rectangle)
from simulation.geometry import GRID_STEP, DistanceField, Obstacles

OFFSET = 0.05
PRODUCT_SPREAD = 0.4
GOAL_SAMPLING = 0.1
QUEUE_GAP = 0.1
JOIN_MARGIN = 0.3
SEED = 1
MAX_SEPARATION_SWEEPS = 20
SEPARATION_TOLERANCE = 0.001
LOCAL_RADIUS = 1.0
AVOIDANCE_RADIUS = 2.0
AVOIDANCE_ANGLE_COS = 0.5
AVOIDANCE_GAIN = 0.6
MAX_AVOIDANCE = 1.0
REROUTE_RADIUS = 1.0
REROUTE_PENALTY = 2.0
# Indicators recorded at every time step (see `_record`). contact_pairs: pairs pushed apart
# during the step; new_contacts: clients that go from "apart" to "in contact"; intensity:
# overlap of a pair before correction, in m (total and max over the overlapping pairs);
# density: clients present / free area; local_density: highest density around a client
# (clients within LOCAL_RADIUS, itself included, divided by the disc area), in clients/m²;
# max_pressure: highest total overlap (sum of a client's own pair intensities), in m.
SERIES = ("time", "present", "queuing", "exited", "contact_pairs", "new_contacts",
		  "overlapping_pairs", "total_intensity",
		  "max_intensity", "density", "local_density", "max_pressure")


class StoreModel(mesa.Model):
	def __init__(self, config_path="configs/reference.json", rng=SEED, max_clients=None):
		super().__init__(rng=rng)
		self.config = load_config(config_path)
		self.behavior = self.config["client_behavior"]
		self.profiles = self.behavior["profiles"]
		self.max_radius = max(p["radius"] for p in self.profiles)
		self.parameters = self.config["parameters"]
		self.time_step = self.parameters["time_step"]
		self.current_time = 0.0
		self.max_clients = max_clients
		self.max_overlap = 0.0
		self.series = {key: [] for key in SERIES}
		self._step_contacts = (0, 0, 0, 0.0, 0.0)
		self.avoidance_bias = {}

		width = self.config["store"]["width"]
		height = self.config["store"]["height"]
		self.space = ContinuousSpace([[0, width], [0, height]], torus=False, random=self.random)

		zones = [zone for _, zone in obstacles_of(self.config)]
		directions = [(rectangle(z), DIRECTIONS[z["direction"]]) for z in one_way_zones(self.config)]
		self.obstacles = Obstacles(zones, width, height, self.max_radius,
								   self.parameters["ball_radius"], directions)

		self.stocks = {r["id"]: r["stock"] for r in self.config["resources"]}
		open_checkouts = [c["id"] for c in self.config.get("checkouts", []) if c["open"]]
		self.heading = {c: [] for c in open_checkouts}
		self.queues = {c: [] for c in open_checkouts}
		self.served = {c: [] for c in open_checkouts}
		self.checkout_log = []
		self.fields = {}
		self.clients = []
		self.pending = self._arrivals()
		self.total_clients = len(self.pending)
		self._admit()

	def _arrivals(self):
		arrivals = [(d.get("arrival", 0.0), d) for d in self.config["clients"]]
		flow = self.config.get("client_flow")
		if flow:
			entrances = [d["name"] for d in self.config["doors"] if d["type"] in ENTRANCE_TYPES]
			taken = {d["id"] for d in self.config["clients"]}
			number = 0
			for k in range(flow["count"]):
				number += 1
				while f"client_{number}" in taken:
					number += 1
				description = {"id": f"client_{number}", "door": entrances[k % len(entrances)],
							   "products": list(flow["products"])}
				arrivals.append((k * flow["interval"], description))
		arrivals.sort(key=lambda a: a[0])
		return arrivals[:self.max_clients]

	def _admit(self):
		while self.pending and self.pending[0][0] <= self.current_time + 1e-9:
			_, description = self.pending.pop(0)
			self.clients.append(self._create_client(description))

	def _create_client(self, description):
		doors = {d["name"]: d for d in self.config["doors"]}
		resources = {r["id"]: r for r in self.config["resources"]}

		start = self._door_point(doors[description["door"]])
		steps = []
		for product_id in self._draw_products(description["products"]):
			steps.append({"state": "to_product", "field": self.product_field(resources[product_id]),
						  "product": product_id})
			steps.append({"state": "picking", "duration": self.behavior["pick_time"],
						  "product": product_id})
		steps.append({"state": "to_checkout"})
		steps.append({"state": "paying"})
		steps.append({"state": "to_exit"})
		return Client(self, description["id"], start, steps, self._draw_profile())

	def _draw_products(self, products):
		return [self.random.choice(p) if isinstance(p, list) else p for p in products]

	def _draw_profile(self):
		return self.random.choices(self.profiles, weights=[p["weight"] for p in self.profiles])[0]

	def take(self, product_id):
		if self.stocks[product_id] <= 0:
			return False
		self.stocks[product_id] -= 1
		return True

	def payment_duration(self, items):
		return self.parameters["payment_base_time"] + self.parameters["payment_time_per_item"] * items

	def _field(self, key, goal):
		if key not in self.fields:
			self.fields[key] = DistanceField(self.obstacles, goal())
		return self.fields[key]

	def _segment(self, a, b):
		n = max(1, round(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 / GOAL_SAMPLING))
		return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]

	def _door_goal(self, door):
		d = self.max_radius + OFFSET
		width = self.config["store"]["width"]
		height = self.config["store"]["height"]
		margin = min(self.max_radius + 0.1, door["width"] / 2)
		start, end = margin, door["width"] - margin
		return {
			"bottom": self._segment((door["x"] + start, d), (door["x"] + end, d)),
			"top": self._segment((door["x"] + start, height - d), (door["x"] + end, height - d)),
			"left": self._segment((d, door["y"] + start), (d, door["y"] + end)),
			"right": self._segment((width - d, door["y"] + start), (width - d, door["y"] + end)),
		}[door["wall"]]

	def _door_point(self, door):
		goal = self._door_goal(door)
		return goal[self.random.randrange(len(goal))]

	def product_field(self, resource):
		return self._field(("product", resource["id"]), lambda: self._product_goal(resource))

	def reroute_field(self, product_id, present):
		resource = next(r for r in self.config["resources"] if r["id"] == product_id)
		ny, nx = self.obstacles.cost.shape
		xs = (np.arange(nx) + 0.5) * GRID_STEP
		ys = (np.arange(ny) + 0.5) * GRID_STEP
		x, y = np.meshgrid(xs, ys)
		cost = self.obstacles.cost.copy()
		for client in present:
			cx, cy = client.position
			cost += REROUTE_PENALTY * np.clip(1 - np.hypot(x - cx, y - cy) / REROUTE_RADIUS, 0, 1)
		crowd = Obstacles.__new__(Obstacles)
		crowd.free, crowd.cost, crowd.direction = self.obstacles.free, cost, self.obstacles.direction
		return DistanceField(crowd, self._product_goal(resource))

	def _product_goal(self, resource):
		shelf = next(w for w in self.config["walls"] if w["id"] == resource["shelf"])
		x, y = resource["x"], resource["y"]
		d = self.max_radius + self.obstacles.thickness + OFFSET
		if abs(x - shelf["x"]) < 1e-9 or abs(x - (shelf["x"] + shelf["width"])) < 1e-9:
			x = x - d if abs(x - shelf["x"]) < 1e-9 else x + d
			low = max(y - PRODUCT_SPREAD, shelf["y"])
			high = min(y + PRODUCT_SPREAD, shelf["y"] + shelf["height"])
			return self._segment((x, low), (x, high))
		y = y - d if abs(y - shelf["y"]) < 1e-9 else y + d
		low = max(x - PRODUCT_SPREAD, shelf["x"])
		high = min(x + PRODUCT_SPREAD, shelf["x"] + shelf["width"])
		return self._segment((low, y), (high, y))

	def _checkout_point(self, checkout):
		return (checkout["x"] - self.parameters["checkout_distance"],
				checkout["y"] + checkout["height"] / 2)

	def _exits(self):
		return [d for d in self.config["doors"] if d["type"] in EXIT_TYPES]

	def checkout_field(self, checkout):
		x, y = self._checkout_point(checkout)
		start = (x - self.parameters["checkout_distance"], y)
		return self._field(("checkout", checkout["id"]),
						   lambda: self._segment(start, (checkout["x"], y)))

	def pushed_past_checkout(self, checkout_id, client):
		"""True when a client of the line has been pushed past the payment spot by the ones
		behind it. The lane is one way, so it cannot walk back up: it pays where it is."""
		checkout = next(c for c in self.config["checkouts"] if c["id"] == checkout_id)
		point = np.array(self._checkout_point(checkout))
		return (math.isinf(client.field.value(client.position))
				and np.linalg.norm(client.position - point) <= checkout["height"])

	def exit_field(self):
		return self._field(("exit",), lambda: [p for door in self._exits() for p in self._door_goal(door)])

	def remaining_payment(self, client):
		if client.state == "paying":
			return max(0.0, client.wait)
		return self.payment_duration(client.items)

	def queue_wait(self, checkout_id):
		waiting = self.queues[checkout_id] + self.heading[checkout_id]
		return sum(self.remaining_payment(c) for c in waiting)

	def checkout_cost(self, checkout, client):
		there = self.checkout_field(checkout).value(client.position)
		back = self.exit_field().value(self._checkout_point(checkout))
		walk = (there + back) / client.profile["max_speed"]
		return walk + self.queue_wait(checkout["id"])

	def choose_checkout(self, client):
		best = None
		for checkout in self.config.get("checkouts", []):
			if not checkout["open"]:
				continue
			cost = self.checkout_cost(checkout, client)
			if best is None or cost < best[0]:
				best = (cost, checkout)
		checkout = best[1]
		self.heading[checkout["id"]].append(client)
		self.checkout_log.append((self.current_time, checkout["id"], client.identifier, "chosen"))
		return checkout["id"], self.checkout_field(checkout)

	def queue_spacing(self, a, b):
		return a.profile["radius"] + b.profile["radius"] + QUEUE_GAP

	def reaches_queue(self, checkout_id, client):
		"""True when a client walking to the checkout has reached the end of its line.

		The line has no fixed places: each client stands `queue_spacing` behind the one in
		front of it, along the path that leads to the checkout. It forms in the checkout
		lane and goes back up into the store when it is longer than the lane."""
		queue = self.queues[checkout_id]
		if not queue:
			return client.field.value(client.position) <= ARRIVAL_DISTANCE
		# Only right behind the last one: a client that comes from the side of a long line
		# must first walk to its end (see `queue_tail`), instead of stopping where it is.
		last = queue[-1]
		return (np.linalg.norm(client.position - last.position)
				<= self.queue_spacing(client, last) + JOIN_MARGIN)

	def queue_tail(self, checkout_id, client):
		"""Position of the last client of the line when a client walking to the checkout must
		go straight to it, None when it just follows the path to the checkout.

		The path leads to the end of the line as long as the client is behind it. A client
		that is already closer to the checkout than the last one (it came from the side of a
		line that goes back up into the store) would walk along the line: it goes to the
		last one in a straight line instead, as soon as it can see it."""
		queue = self.queues[checkout_id]
		if not queue:
			return None
		last = queue[-1]
		if (client.field.value(client.position)
				>= client.field.value(last.position) + self.queue_spacing(client, last)):
			return None
		return last.position if self.in_sight(client.position, last.position) else None

	def in_sight(self, a, b):
		"""True when a client can walk in a straight line from a to b without hitting an
		obstacle (checked on the grid of free cells of the distance fields)."""
		free = self.obstacles.free
		ny, nx = free.shape
		n = max(1, math.ceil(np.linalg.norm(b - a) / (GRID_STEP / 2)))
		for k in range(n + 1):
			x, y = a + (b - a) * k / n
			if not free[min(max(int(y / GRID_STEP), 0), ny - 1), min(max(int(x / GRID_STEP), 0), nx - 1)]:
				return False
		return True

	def gap_in_queue(self, checkout_id, client):
		"""Free distance in front of a client in a line, None for the first one (only the
		first one can reach the payment spot)."""
		queue = self.queues[checkout_id]
		rank = queue.index(client)
		if rank == 0:
			return None
		if math.isinf(client.field.value(client.position)):
			return 0.0  # pushed past the payment spot: waits there for its turn
		ahead = queue[rank - 1]
		# The client in front may be reached by another path: the gap is also counted along
		# the path, so that no one walks past it.
		along = client.field.value(client.position) - client.field.value(ahead.position)
		straight = float(np.linalg.norm(client.position - ahead.position))
		return max(0.0, min(along, straight) - self.queue_spacing(client, ahead))

	def join_queue(self, checkout_id, client):
		self.heading[checkout_id].remove(client)
		self.queues[checkout_id].append(client)
		self.checkout_log.append((self.current_time, checkout_id, client.identifier, "joined"))

	def start_service(self, checkout_id, client):
		self.checkout_log.append((self.current_time, checkout_id, client.identifier, "served"))

	def release_checkout(self, checkout_id, client):
		queue = self.queues[checkout_id]
		assert queue and queue[0] is client, "only the first client of the line can pay"
		queue.pop(0)
		self.served[checkout_id].append(client.identifier)
		self.checkout_log.append((self.current_time, checkout_id, client.identifier, "left"))

	@property
	def present_clients(self):
		return [c for c in self.clients if c.state != "exited"]

	@property
	def exited_clients(self):
		return [c for c in self.clients if c.state == "exited"]

	def step(self):
		active = self.present_clients
		self.avoidance_bias = self._avoidance_bias(active)
		for client in active:
			client.step()
		self._separate_clients()
		time = round(self.current_time + self.time_step, 10)
		for client in active:
			client.trajectory.append((time, *client.position, client.speed, client.pressure))
		self.current_time = time
		self._record()
		self._admit()
		if not self.pending and not self.present_clients:
			self.running = False

	def free_area(self):
		"""Floor area left to the clients, in m²: the store minus walls, shelves and
		checkouts (obstacles never overlap, see `validate_config`)."""
		store = self.config["store"]["width"] * self.config["store"]["height"]
		return store - sum(z["width"] * z["height"] for _, z in obstacles_of(self.config))

	def local_density(self, clients):
		"""Highest number of clients per m² around a client: the clients whose center is
		within LOCAL_RADIUS of its own (itself included), divided by the disc area. It shows
		the crowds that the mean density over the whole store hides."""
		if not clients:
			return 0.0
		positions = np.array([c.position for c in clients])
		offsets = positions[:, None] - positions[None, :]
		near = np.hypot(offsets[..., 0], offsets[..., 1]) <= LOCAL_RADIUS
		return int(near.sum(axis=1).max()) / (math.pi * LOCAL_RADIUS ** 2)

	def save_series(self, path):
		"""Writes the indicators recorded at every time step to a CSV file, one line per
		time step, one column per indicator (see SERIES)."""
		path = Path(path)
		path.parent.mkdir(parents=True, exist_ok=True)
		with open(path, "w", newline="", encoding="utf-8") as f:
			writer = csv.writer(f)
			writer.writerow(SERIES)
			writer.writerows(zip(*(self.series[key] for key in SERIES)))

	def _record(self):
		"""Appends the indicators of the time step that just ended to `series`."""
		present = self.present_clients
		pairs, new, overlapping, total, peak = self._step_contacts
		values = {
			"time": self.current_time,
			"present": len(present),
			"queuing": sum(c.state in ("queuing", "paying") for c in present),
			"exited": len(self.clients) - len(present),
			"contact_pairs": pairs,
			"new_contacts": new,
			"overlapping_pairs": overlapping,
			"total_intensity": total,
			"max_intensity": peak,
			"density": len(present) / self.free_area(),
			"local_density": self.local_density(present),
			"max_pressure": max((c.pressure for c in present), default=0.0),
		}
		for key in SERIES:
			self.series[key].append(values[key])
		self._step_contacts = (0, 0, 0, 0.0, 0.0)

	def _avoidance_bias(self, present):
		"""Lateral steering angle (rad) each client adds to its heading to anticipate a nearby
		client ahead."""
		bias = {client: 0.0 for client in present}
		if len(present) < 2:
			return bias
		positions = np.array([c.position for c in present])
		headings = np.array([_wanted_direction(c) for c in present])
		states = np.array([c.state for c in present], dtype=object)
		checkouts = np.array(["" if c.checkout is None else c.checkout for c in present], dtype=object)
		caution = np.array([c.profile["caution"] for c in present])
		radius = AVOIDANCE_RADIUS

		offsets = positions[None, :, :] - positions[:, None, :]
		distances = np.hypot(offsets[..., 0], offsets[..., 1])
		np.fill_diagonal(distances, math.inf)
		ahead = offsets[..., 0] * headings[:, None, 0] + offsets[..., 1] * headings[:, None, 1]
		side = headings[:, None, 0] * offsets[..., 1] - headings[:, None, 1] * offsets[..., 0]

		valid = (distances < radius) & (ahead > AVOIDANCE_ANGLE_COS * distances)
		valid[np.isin(states, ("queuing", "paying", "picking")), :] = False
		own_queue = ((states == "to_checkout")[:, None] & (checkouts[:, None] == checkouts[None, :])
					 & (checkouts[:, None] != ""))
		valid &= ~own_queue

		strength = np.where(valid, (radius - distances) / radius, 0.0)
		signed = np.where(side >= 0, -1.0, 1.0)
		total = np.clip((strength * signed).sum(axis=1) * AVOIDANCE_GAIN * caution, -MAX_AVOIDANCE, MAX_AVOIDANCE)
		return dict(zip(present, total))

	def _separate_clients(self):
		"""Projects the positions reached after `Client.step` onto the admissible configuration
		where no two clients overlap and none penetrates an obstacle, following Maury's idea:
		repeatedly push apart every overlapping pair, respecting obstacles each time, until all
		exclusion constraints are satisfied at once (approximating the closest admissible
		configuration to the one each client wanted on its own)."""
		present = self.present_clients
		if len(present) < 2:
			for client in present:
				client.in_client_contact = False
				client.pressure = 0.0
			return
		radii = np.array([c.profile["radius"] for c in present])
		diameters = radii[:, None] + radii[None, :]
		touched = set()
		touched_pairs = set()
		intensities = []
		for sweep in range(MAX_SEPARATION_SWEEPS):
			positions = np.array([c.position for c in present])
			offsets = positions[:, None] - positions[None, :]
			distances = np.hypot(offsets[..., 0], offsets[..., 1])
			pairs = list(zip(*np.nonzero(np.triu(distances < diameters - SEPARATION_TOLERANCE, k=1))))
			if sweep == 0:
				# Intensity of a contact: the overlap the clients wanted before correction.
				intensities = [diameters[i, j] - float(distances[i, j]) for i, j in pairs]
				initial_pairs = pairs
			touched_pairs.update(pairs)
			if not pairs:
				break
			for i, j in pairs:
				touched.add(i)
				touched.add(j)
				a, b = present[i], present[j]
				delta = a.position - b.position
				distance = float(np.linalg.norm(delta))
				direction = delta / distance if distance > 1e-9 else np.array([1.0, 0.0])
				push = (diameters[i, j] - distance) / 2
				a.position = self.obstacles.push_out(a.position + direction * push, a.profile["radius"])[0]
				b.position = self.obstacles.push_out(b.position - direction * push, b.profile["radius"])[0]
		positions = np.array([c.position for c in present])
		offsets = positions[:, None] - positions[None, :]
		distances = np.hypot(offsets[..., 0], offsets[..., 1])
		for i, j in zip(*np.nonzero(np.triu(distances < diameters, k=1))):
			residual = diameters[i, j] - float(distances[i, j])
			self.max_overlap = max(self.max_overlap, residual)
		new = 0
		pressure = [0.0] * len(present)
		for (i, j), intensity in zip(initial_pairs, intensities):
			pressure[i] += intensity
			pressure[j] += intensity
		for index, client in enumerate(present):
			in_contact = index in touched
			if in_contact and not client.in_client_contact:
				client.client_contact_count += 1
				new += 1
			client.in_client_contact = in_contact
			client.pressure = pressure[index]
		self._step_contacts = (len(touched_pairs), new, len(intensities), sum(intensities),
							   max(intensities, default=0.0))

	def simulate(self, max_duration=3600.0):
		while self.running and self.current_time < max_duration:
			self.step()
		return self


def _wanted_direction(client):
	if client.field is not None:
		direction = client.field.direction(client.position)
		if direction is not None:
			return direction
	return client.heading
