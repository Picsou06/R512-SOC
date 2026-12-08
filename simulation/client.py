import math

import numpy as np
from mesa.experimental.continuous_space import ContinuousSpaceAgent

RELEASE_DISTANCE = 0.05
ARRIVAL_DISTANCE = 0.1
SHELF_VISIBILITY = 2.0
PROGRESS_MARGIN = 0.1
REROUTE_LIMIT = 3
MIN_TURN_SPEED = 0.3
HEADING_NOISE = math.radians(3.0)

STATES = {
	"to_product": "Going to product",
	"picking": "Picking product",
	"to_checkout": "Going to checkout",
	"queuing": "Waiting in line",
	"paying": "Paying",
	"to_exit": "Leaving",
	"exited": "Left",
}


class Client(ContinuousSpaceAgent):

	def __init__(self, model, identifier, start, steps, profile):
		super().__init__(model.space, model)
		self.identifier = identifier
		self.profile = profile
		self.position = np.array(start, dtype=float)
		self.heading = np.array([0.0, 1.0])
		self.speed = 0.0
		self.steps = list(steps)
		self.state = None
		self.field = None
		self.product = None
		self.wait = 0.0
		self.items = 0
		self.basket = []
		self.checkout = None
		self.normal = None
		self.released = True
		self.contact_count = 0
		self.in_client_contact = False
		self.client_contact_count = 0
		self.pressure = 0.0
		self.progress_time = model.current_time
		self.best_remaining = math.inf
		self.reroute_count = 0
		self.total_reroutes = 0
		self.trajectory = [(model.current_time, *self.position, 0.0, 0.0)]
		self.log = [(model.current_time, "entered")]
		self._next_step()

	@property
	def in_contact(self):
		return self.normal is not None

	@property
	def label(self):
		return STATES[self.state]

	def _next_step(self):
		if not self.steps:
			self.state = "exited"
			self.log.append((self.model.current_time, "exited"))
			return
		step = self.steps.pop(0)
		if step["state"] == "picking" and not self.model.take(step["product"]):
			self.log.append((self.model.current_time, "out_of_stock"))
			return self._next_step()
		if step["state"] == "picking":
			self.items += 1
			self.basket.append(step["product"])
		if step["state"] == "to_checkout":
			if not self.items:
				self.steps = [s for s in self.steps if s["state"] != "paying"]
				return self._next_step()
			self.checkout, field = self.model.choose_checkout(self)
			step = {**step, "field": field}
		elif step["state"] == "paying":
			self.model.start_service(self.checkout, self)
			step = {**step, "duration": self.model.payment_duration(self.items)}
		elif step["state"] == "to_exit":
			step = {**step, "field": self.model.exit_field()}
		self.state = step["state"]
		self.product = step.get("product")
		self.log.append((self.model.current_time, self.state))
		if "field" in step:
			self.field = step["field"]
			self.progress_time = self.model.current_time
			self.best_remaining = math.inf
			self.reroute_count = 0
		else:
			self.wait = step["duration"]

	def _reroute(self):
		"""Switches to a path that avoids the current crowd around it, once progress toward a
		product has stalled. Clients that push through crowds (profile caution <= 1) try this,
		those that wait calmly (caution > 1) never do: they wait in place instead."""
		if self.profile["caution"] > 1.0 or self.product is None or self.reroute_count >= REROUTE_LIMIT:
			return False
		self.field = self.model.reroute_field(self.product, self.model.present_clients)
		self.reroute_count += 1
		self.total_reroutes += 1
		return True

	def step(self):
		dt = self.model.time_step
		if self.state == "exited":
			return
		if self.state in ("picking", "paying"):
			self.wait -= dt
			if self.wait <= 1e-9:
				if self.state == "paying":
					self.model.release_checkout(self.checkout, self)
				self._next_step()
		elif self.state == "to_checkout":
			if self.model.reaches_queue(self.checkout, self):
				self.model.join_queue(self.checkout, self)
				self.state = "queuing"
				self.log.append((self.model.current_time, self.state))
			else:
				tail = self.model.queue_tail(self.checkout, self)
				if tail is None:
					self._move(dt)
				else:
					last = self.model.queues[self.checkout][-1]
					free = float(np.linalg.norm(tail - self.position)) - self.model.queue_spacing(self, last)
					self._move(dt, max(0.0, free), toward=tail)
		elif self.state == "queuing":
			gap = self.model.gap_in_queue(self.checkout, self)
			if gap is None and self.model.pushed_past_checkout(self.checkout, self):
				self.speed = 0.0
				self._next_step()
			elif self._move(dt, gap):
				self._next_step()
		elif self._move(dt):
			self._next_step()

	def _move(self, dt, gap=None, toward=None):
		"""Moves along the field and returns True once at its goal. `gap`, when given, is the
		free distance in front of a client waiting in a line: it stops there and never counts
		as arrived, since only the first one of the line goes to the payment spot. `toward`,
		when given, is a point to walk to in a straight line instead of following the field
		(the end of a line, with `gap` the distance left to it)."""
		b = self.model.behavior
		profile = self.profile
		obstacles = self.model.obstacles
		remaining = self.field.value(self.position)
		if gap is not None:
			remaining = min(remaining, gap)
		if self.state == "to_product":
			if remaining <= SHELF_VISIBILITY and self.product is not None \
					and self.model.stocks[self.product] <= 0:
				remaining = ARRIVAL_DISTANCE
			elif remaining < self.best_remaining - PROGRESS_MARGIN:
				self.best_remaining = remaining
				self.progress_time = self.model.current_time
			elif self.model.current_time - self.progress_time > b["reroute_patience"] \
					and self._reroute():
				remaining = self.field.value(self.position)
				self.best_remaining = remaining
				self.progress_time = self.model.current_time
		if remaining <= ARRIVAL_DISTANCE:
			self.speed = 0.0
			return gap is None

		if toward is None:
			wanted = self.field.direction(self.position)
		else:
			wanted = (toward - self.position) / max(float(np.linalg.norm(toward - self.position)), 1e-9)
		gap = self.model.random.uniform(-HEADING_NOISE, HEADING_NOISE)
		if wanted is not None:
			gap += signed_angle(self.heading, wanted)
		turn = gap + self.model.avoidance_bias.get(self, 0.0)
		max_turn = b["lateral_acceleration"] / max(self.speed, MIN_TURN_SPEED) * dt
		self.heading = _rotate(self.heading, max(-max_turn, min(max_turn, turn)))

		wanted_speed = min(profile["max_speed"], math.sqrt(2 * b["deceleration"] * remaining), remaining / dt)
		wanted_speed *= max(0.0, math.cos(gap))
		if wanted_speed > self.speed:
			self.speed = min(wanted_speed, self.speed + profile["acceleration"] * dt)
		else:
			self.speed = max(wanted_speed, self.speed - b["deceleration"] * dt)

		wanted_position = self.position + self.heading * self.speed * dt
		if self.field.reachable(self.position):
			wanted_position = obstacles.respect_direction(self.position, wanted_position)
		new, self.normal = obstacles.push_out(wanted_position, profile["radius"])
		if self.normal is not None:
			self.speed = min(self.speed, float(np.linalg.norm(new - self.position)) / dt)
			if self.released:
				self.contact_count += 1
				self.released = False
		elif obstacles.distance(new, profile["radius"]) > RELEASE_DISTANCE:
			self.released = True
		self.position = new
		return False


def signed_angle(u, v):
	return math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])


def _rotate(u, angle):
	c, s = math.cos(angle), math.sin(angle)
	return np.array([c * u[0] - s * u[1], s * u[0] + c * u[1]])
