import math
import os
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import solara
import solara.lab
from mesa.visualization.utils import force_update, update_counter

from simulation.client import MIN_TURN_SPEED, STATES, signed_angle
from simulation.model import StoreModel
from simulation.visualization import PRESSURE_SCALE, STATE_COLORS
from simulation.web_view import (Frame, collision_boxes_svg, distance_focus_svg, distance_map_svg,
								 distance_window, hover_targets, store_svg, trajectories_svg, waves_svg)

PRECOMPUTE = os.environ.get("STORE_PRECOMPUTE") == "1"

DEFAULT_CONFIG = "configs/reference.json"
MANY_CLIENTS = 10
FRAME_PERIOD = 0.1
MAX_DURATION = 3600.0
SPEEDS = {"x0.5": 0.5, "x1": 1.0, "x2": 2.0, "x5": 5.0}


def _pace(time_step, factor):
	period = max(FRAME_PERIOD, time_step / factor)
	return period, max(1, round(period * factor / time_step))


def _create_model(path, distance_mode=False):
	try:
		return StoreModel(path, max_clients=1 if distance_mode else None), None
	except (OSError, ValueError, KeyError, TypeError) as e:
		return None, f"{type(e).__name__}: {e}"


def _collision_boxes(model):
	return bool(model and model.config.get("display", {}).get("collision_boxes", False))


def _labels(model):
	return bool(model and model.config.get("display", {}).get("labels", True))


def _modification_time(path):
	try:
		return os.path.getmtime(path)
	except OSError:
		return None


def _config_files():
	return sorted(str(p).replace(os.sep, "/") for p in Path("configs").rglob("*.json"))


def _client_svg(client, frame, radius, transition_ms, full_label, labels):
	v = solara.v
	x, y = frame.x(client.position[0]), frame.y(client.position[1])
	color = STATE_COLORS[client.state]
	heading_x, heading_y = client.heading[0] * radius * 0.85, client.heading[1] * radius * 0.85
	pressure = min(1.0, client.pressure / PRESSURE_SCALE)
	if client.in_contact:
		stroke, stroke_width = "#ff1744", 0.12
	elif pressure > 0:
		stroke, stroke_width = "#ff1744", 0.07 + 0.1 * pressure
	else:
		stroke, stroke_width = "white", 0.07
	children = [
		v.Html(tag="circle", attributes={"r": radius, "fill": color,
										 "stroke": stroke, "stroke-width": stroke_width,
										 "stroke-opacity": max(0.5, pressure) if pressure > 0 else 1}),
		v.Html(tag="line", attributes={"x1": 0, "y1": 0, "x2": round(heading_x, 3),
									   "y2": round(-heading_y, 3), "stroke": "white",
									   "stroke-width": 0.09, "stroke-linecap": "round"}),
	]
	if labels:
		if client.state in ("picking", "paying"):
			detail = f"{client.wait:.0f} s"
		else:
			detail = f"{client.speed:.1f} m/s"
		if full_label:
			detail = f"{client.label} · {detail}"
		children.append(
			v.Html(tag="text", attributes={"y": -radius - 0.3,
										   "font-size": 0.45 if full_label else 0.36,
										   "text-anchor": "middle", "fill": color,
										   "stroke": "white", "stroke-width": 0.12,
										   "paint-order": "stroke",
										   "font-family": "Roboto, Arial, sans-serif",
										   "font-weight": "bold"},
				   children=[detail]))
	return v.Html(
		tag="g",
		style_=f"transform: translate({x}px, {y}px); pointer-events: none; "
			   f"transition: transform {transition_ms}ms linear",
		children=children,
	)


@solara.component
def HoverZone(name, tag, attributes, hovered):
	zone = solara.v.Html(tag=tag, attributes=attributes)
	solara.v.use_event(zone, "mouseenter", lambda *_: hovered.set(name))
	solara.v.use_event(zone, "mouseleave", lambda *_: hovered.set(None))
	return zone


def _followed(present, distance_mode):
	"""Client suivi par la carte des distances (le seul client, tant qu'il est dans le magasin)."""
	if not distance_mode or not present:
		return None
	client = present[0]
	return client if client.field is not None else None


@solara.component
def StoreView(model, present, time, stocks, transition_ms, collision_boxes, distance_mode, labels):
	frame = solara.use_memo(lambda: Frame(model.config), dependencies=[id(model)])
	hovered = solara.use_reactive(None)
	targets = solara.use_memo(lambda: hover_targets(model, frame), dependencies=[id(model)])
	waves = solara.use_memo(
		lambda: waves_svg(targets[hovered.value][2](), frame) if hovered.value in targets else "",
		dependencies=[id(model), hovered.value])
	followed = _followed(present, distance_mode)
	view_box = frame.view_box
	distances = ""
	if followed is not None:
		window = distance_window(frame, followed.position)
		view_box = " ".join(f"{v:.3f}" for v in window)
		distances = (distance_map_svg(followed.field, frame, window)
					 + distance_focus_svg(followed.field, frame, followed.position))
		transition_ms = 0
	stocks_key = tuple(sorted(stocks.items()))
	background = solara.use_memo(lambda: store_svg(model.config, stocks),
								 dependencies=[id(model), stocks_key])
	ratio = frame.view_width / frame.view_height
	layer = "position:absolute;inset:0;width:100%;height:100%"

	few = model.total_clients <= MANY_CLIENTS
	moving = [_client_svg(client, frame, client.profile["radius"], transition_ms, few, labels)
			  .key(client.identifier) for client in present]
	zones = [HoverZone(name, tag, attributes, hovered).key(name)
			 for name, (tag, attributes, _) in targets.items()]

	solara.v.Html(
		tag="div",
		style_=f"position:relative;width:100%;max-width:calc((100vh - 140px) * {ratio:.4f});"
			   f"aspect-ratio:{ratio:.4f}",
		children=[
			solara.HTML(tag="div", style=layer, unsafe_innerHTML=(
				f'<svg viewBox="{view_box}" style="width:100%;height:100%;display:block">'
				f"{background}</svg>")),
			solara.HTML(tag="div", style=layer, unsafe_innerHTML=(
				f'<svg viewBox="{view_box}" style="width:100%;height:100%;display:block">'
				f"{waves}</svg>")),
			solara.HTML(tag="div", style=layer, unsafe_innerHTML=(
				f'<svg viewBox="{view_box}" style="width:100%;height:100%;display:block">'
				f"{distances}"
				f"{trajectories_svg(model, frame, time) if few else ''}"
				f"{collision_boxes_svg(model.obstacles, frame) if collision_boxes else ''}</svg>")),
			solara.v.Html(tag="svg", attributes={"viewBox": view_box},
						  style_=layer + (";opacity:0.55" if followed is not None else ""),
						  children=zones + moving),
		],
	)


@solara.component
def ComputingView(model, progress, preview):
	"""Takes the place of StoreView while the simulation is precomputed, same size: a blurred,
	randomly chosen snapshot of the simulation so far, with the progress overlaid."""
	percent = round(progress * 100)
	overlay = solara.v.Html(
		tag="div",
		style_="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;"
			   "justify-content:center;gap:12px;background:rgba(10,14,17,0.5)",
		children=[
			solara.Text(f"Computing the simulation… {percent}%", style="font-size:16px;color:white"),
			solara.v.Html(tag="div", style_="width:50%",
						  children=[solara.ProgressLinear(value=percent)]),
		],
	)
	if preview is None:
		frame = Frame(model.config)
		ratio = frame.view_width / frame.view_height
		background = solara.v.Html(
			tag="div",
			style_=f"width:100%;max-width:calc((100vh - 140px) * {ratio:.4f});aspect-ratio:{ratio:.4f};"
				   f"background:#1e272c;border-radius:4px",
		)
	else:
		background = solara.v.Html(
			tag="div",
			style_="filter:blur(6px) brightness(0.6);",
			children=[StoreView(model, preview.present, preview.time, preview.stocks,
								0, False, False, False)],
		)
	solara.v.Html(tag="div", style_="position:relative", children=[background, overlay])


def _distance_details(model, client):
	lines = [f"<b>Cost to goal d:</b> {client.field.value(client.position):.2f}"]
	wanted = client.field.direction(client.position)
	heading = client.heading
	if wanted is not None:
		gap = signed_angle(heading, wanted)
		lines.append(f"<b>Wanted direction −∇d:</b> "
					 f"{math.degrees(math.atan2(wanted[1], wanted[0])):.0f}°")
		lines.append(f"<b>Heading θ:</b> {math.degrees(math.atan2(heading[1], heading[0])):.0f}° "
					 f"(gap α {math.degrees(gap):.0f}°)")
	omega = model.behavior["lateral_acceleration"] / max(client.speed, MIN_TURN_SPEED)
	lines.append(f"<b>Max turn rate:</b> {math.degrees(omega):.0f}°/s at {client.speed:.2f} m/s")
	lines.append("<span style='opacity:0.7'>solid square: client cell · dashed: lowest "
				 "neighbour · blue arrow: −∇d</span>")
	return lines


# Mode "en direct" (par defaut) : le modele avance pas a pas pendant la lecture. Comme
# StoreModel.step() modifie le modele sur place, Solara ne voit pas le changement tout
# seul : on utilise le compteur de mesa (force_update/update_counter) pour forcer le
# nouvel affichage, comme dans l'ancienne interface Mesa.

@solara.component
def LiveStoreView(model, transition_ms, collision_boxes, distance_mode, labels):
	update_counter.get()
	StoreView(model, model.present_clients, model.current_time, model.stocks,
			  transition_ms, collision_boxes, distance_mode, labels)


@solara.component
def LiveInformation(model, distance_mode):
	update_counter.get()
	lines = [f"<b>Time:</b> {model.current_time:.1f} s"]
	followed = _followed(model.present_clients, distance_mode)
	if followed is not None:
		lines += _distance_details(model, followed)
	if model.total_clients > MANY_CLIENTS:
		lines += _live_summary(model)
	else:
		for client in model.clients:
			if client.state == "exited":
				lines.append(f"<b>{client.identifier}:</b> left at {client.log[-1][0]:.1f} s")
			else:
				lines.append(f"<b>{client.identifier}:</b> {client.label.lower()}, "
							 f"{client.speed:.1f} m/s")
			lines.append(f"&nbsp;&nbsp;obstacle contacts: {client.contact_count}")
	solara.HTML(tag="div", unsafe_innerHTML="<br>".join(lines), style="line-height:1.8;font-size:14px")


def _live_summary(model):
	present = model.present_clients
	exited = model.exited_clients
	lines = [f"<b>Clients entered:</b> {len(model.clients)} / {model.total_clients}",
			 f"<b>In the store:</b> {len(present)}"]
	for state in STATE_COLORS:
		count = sum(1 for c in present if c.state == state)
		if count:
			lines.append(f"&nbsp;&nbsp;<span style='color:{STATE_COLORS[state]}'>&#9679;</span> "
						 f"{STATES[state].lower()}: {count}")
	lines.append(f"<b>Left:</b> {len(exited)}")
	if exited:
		durations = [c.log[-1][0] - c.log[0][0] for c in exited]
		with_items = sum(1 for c in exited if c.items)
		lines.append(f"&nbsp;&nbsp;with purchases: {with_items}, without product: {len(exited) - with_items}")
		lines.append(f"&nbsp;&nbsp;time in store: mean {sum(durations) / len(durations):.1f} s, "
					 f"max {max(durations):.1f} s")
	stocks = ", ".join(f"{name.replace('_', ' ')} {n}" for name, n in model.stocks.items())
	lines.append(f"<b>Stock:</b> {stocks}")
	lines.append(f"<b>Obstacle contacts:</b> {sum(c.contact_count for c in model.clients)}")
	in_contact = sum(1 for c in present if c.in_client_contact)
	max_pressure = max((c.pressure for c in present), default=0.0)
	lines.append(f"<b>Pressure:</b> {in_contact} client(s) in contact, {max_pressure * 100:.0f} cm max")
	return lines


@solara.component
def LivePage():
	initial, initial_error = solara.use_memo(
		lambda: _create_model(DEFAULT_CONFIG), [])
	model = solara.use_reactive(initial)
	path = solara.use_reactive(DEFAULT_CONFIG)
	collision_boxes = solara.use_reactive(_collision_boxes(initial))
	labels = solara.use_reactive(_labels(initial))
	distance_mode = solara.use_reactive(False)
	playing = solara.use_reactive(False)
	speed = solara.use_reactive("x1")
	error = solara.use_reactive(initial_error)

	def dark_theme():
		solara.lab.theme.dark = True

	solara.use_effect(dark_theme, [])

	def load():
		new, problem = _create_model(path.value, distance_mode.value)
		error.set(problem)
		if new is not None:
			model.set(new)
			collision_boxes.set(_collision_boxes(new))
			labels.set(_labels(new))

	def watch_config():
		stop = threading.Event()

		def loop():
			last = _modification_time(path.value)
			while not stop.wait(1.0):
				current = _modification_time(path.value)
				if current != last:
					last = current
					load()

		threading.Thread(target=loop, daemon=True).start()
		return stop.set

	solara.use_effect(watch_config, [path.value])

	def play():
		if not playing.value or model.value is None:
			return None
		stop = threading.Event()
		current = model.value
		factor = SPEEDS[speed.value]
		period, steps_per_frame = _pace(current.time_step, factor)

		def loop():
			next_frame = time.perf_counter()
			while not stop.is_set():
				for _ in range(steps_per_frame):
					if current.running:
						current.step()
				force_update()
				if not current.running:
					playing.set(False)
					return
				next_frame += period
				delay = next_frame - time.perf_counter()
				if delay > 0:
					stop.wait(delay)
				else:
					next_frame = time.perf_counter()

		threading.Thread(target=loop, daemon=True).start()
		return stop.set

	solara.use_effect(play, [playing.value, speed.value, id(model.value)])

	def one_step():
		if model.value is not None and model.value.running:
			model.value.step()
			force_update()

	def restart():
		playing.set(False)
		load()

	def switch_distance_mode(enabled):
		distance_mode.set(enabled)
		restart()

	finished = model.value is None or not model.value.running
	time_step = model.value.time_step if model.value is not None else FRAME_PERIOD
	transition_ms = round(_pace(time_step, SPEEDS[speed.value])[0] * 1000)

	solara.Title("Store simulation")
	solara.Style("""
		.v-checkbox {
			--v-input-control-height: 40px;
		}
		.v-checkbox .v-input__details {
			display: none !important;
		}
	""")
	with solara.Columns([1, 3]):
		with solara.Column():
			with solara.Card("Controls"):
				with solara.Row():
					solara.Button("Pause" if playing.value else "Play",
								  icon_name="mdi-pause" if playing.value else "mdi-play",
								  on_click=lambda: playing.set(not playing.value),
								  disabled=finished, color="primary")
					solara.Button("Step", icon_name="mdi-step-forward", on_click=one_step,
								  disabled=playing.value or finished)
					solara.Button("Restart", icon_name="mdi-restart", on_click=restart)
				solara.Text("Playback speed")
				solara.ToggleButtonsSingle(value=speed, values=list(SPEEDS))
			with solara.Card("Configuration"):
				solara.Select("File", values=_config_files(), value=path, dense=True)
				solara.Checkbox(label="Collision boxes", value=collision_boxes)
				solara.Checkbox(label="Labels", value=labels)
				solara.Checkbox(label="Distance map (1 client)", value=distance_mode.value,
								on_value=switch_distance_mode)
				with solara.CardActions():
					solara.Button("Load", on_click=restart, text=True)
			with solara.Card("Information"):
				if model.value is not None:
					LiveInformation(model.value, distance_mode.value)
		with solara.Column():
			if error.value and model.value is None:
				solara.Error(f"Invalid configuration: {error.value}. Fix the file, "
							 f"the page reloads by itself.")
			elif error.value:
				solara.Error(f"Invalid configuration, the last valid store is still shown. "
							 f"{error.value}")
			if model.value is not None:
				LiveStoreView(model.value, transition_ms, collision_boxes.value, distance_mode.value,
							 labels.value)


# Mode "precalcule" (lance avec STORE_PRECOMPUTE=1, voir server.py --precompute) : le
# modele tourne jusqu'au bout avant l'affichage, avec un instantane par pas de temps
# (frames), pour pouvoir avancer et reculer dans le temps sans relancer la simulation.

@dataclass
class ClientSnapshot:
	"""Rendering state of one present client at one precomputed time step."""
	identifier: str
	order: int
	state: str
	position: tuple
	heading: tuple
	profile: dict
	speed: float
	wait: float
	in_contact: bool
	contact_count: int
	pressure: float
	field: object

	@property
	def label(self):
		return STATES[self.state]


@dataclass
class ModelSnapshot:
	"""Rendering state of the whole store at one precomputed time step."""
	time: float
	stocks: dict
	present: list


def _snapshot(model, order):
	for client in model.clients:
		order.setdefault(client.identifier, len(order))
	present = [ClientSnapshot(c.identifier, order[c.identifier], c.state, tuple(c.position),
							  tuple(c.heading), c.profile, c.speed, c.wait, c.in_contact,
							  c.contact_count, c.pressure, c.field)
			  for c in model.present_clients]
	return ModelSnapshot(model.current_time, dict(model.stocks), present)


def _precompute(model, on_progress=None, on_preview=None):
	"""Runs the simulation to completion once, keeping a lightweight snapshot of every time
	step (`frames`) so that playback can move forward and backward without recomputing, plus
	the exit time, purchase and obstacle contacts of every client that has left (`exits`),
	indexed by its entry order. `on_progress`, when given, is called with the fraction of
	clients that have exited so far (0 to 1), a proxy for how much of the simulation is done
	since it ends once every client has left. `on_preview`, when given, is called at the same
	time with a snapshot picked at random among the frames computed so far."""
	order = {}
	frames = [_snapshot(model, order)]
	exits = []
	seen = set()
	reported = -1
	while model.running and model.current_time < MAX_DURATION:
		model.step()
		frames.append(_snapshot(model, order))
		for client in model.exited_clients:
			if client.identifier not in seen:
				seen.add(client.identifier)
				exits.append((order[client.identifier], client.identifier, client.log[-1][0],
							 bool(client.items), client.log[-1][0] - client.log[0][0],
							 client.contact_count))
		if on_progress is not None and model.total_clients:
			percent = int(100 * len(seen) / model.total_clients)
			if percent != reported:
				reported = percent
				on_progress(percent / 100)
				if on_preview is not None:
					on_preview(random.choice(frames))
	if on_progress is not None:
		on_progress(1.0)
	return frames, exits


@solara.component
def Information(model, current, exits, distance_mode):
	lines = [f"<b>Time:</b> {current.time:.1f} s"]
	followed = _followed(current.present, distance_mode)
	if followed is not None:
		lines += _distance_details(model, followed)
	if model.total_clients > MANY_CLIENTS:
		lines += _summary(current, exits, model.total_clients)
	else:
		lines += _details(current, exits)
	solara.HTML(tag="div", unsafe_innerHTML="<br>".join(lines), style="line-height:1.8;font-size:14px")


def _past_exits(current, exits):
	return [e for e in exits if e[2] <= current.time]


def _details(current, exits):
	"""Per-client lines for a config with few clients, in the order they entered."""
	entries = [(c.order, f"<b>{c.identifier}:</b> {c.label.lower()}, {c.speed:.1f} m/s", c.contact_count)
			   for c in current.present]
	entries += [(order, f"<b>{identifier}:</b> left at {exit_time:.1f} s", contact_count)
				for order, identifier, exit_time, items, duration, contact_count
				in _past_exits(current, exits)]
	lines = []
	for _, line, contacts in sorted(entries, key=lambda e: e[0]):
		lines.append(line)
		lines.append(f"&nbsp;&nbsp;obstacle contacts: {contacts}")
	return lines


def _summary(current, exits, total_clients):
	present = current.present
	past = _past_exits(current, exits)
	lines = [f"<b>Clients entered:</b> {len(present) + len(past)} / {total_clients}",
			 f"<b>In the store:</b> {len(present)}"]
	for state in STATE_COLORS:
		count = sum(1 for c in present if c.state == state)
		if count:
			lines.append(f"&nbsp;&nbsp;<span style='color:{STATE_COLORS[state]}'>&#9679;</span> "
						 f"{STATES[state].lower()}: {count}")
	lines.append(f"<b>Left:</b> {len(past)}")
	if past:
		durations = [e[4] for e in past]
		with_items = sum(1 for e in past if e[3])
		lines.append(f"&nbsp;&nbsp;with purchases: {with_items}, without product: {len(past) - with_items}")
		lines.append(f"&nbsp;&nbsp;time in store: mean {sum(durations) / len(durations):.1f} s, "
					 f"max {max(durations):.1f} s")
	stocks = ", ".join(f"{name.replace('_', ' ')} {n}" for name, n in current.stocks.items())
	lines.append(f"<b>Stock:</b> {stocks}")
	contacts = sum(c.contact_count for c in present) + sum(e[5] for e in past)
	lines.append(f"<b>Obstacle contacts:</b> {contacts}")
	return lines


_cache = {}  # {(path, mtime): (frames, exits)}, shared across reloads: only the config file
			 # changing on disk should trigger a new precompute, not a page reload.


@solara.component
def PrecomputedPage():
	initial, initial_error = solara.use_memo(
		lambda: _create_model(DEFAULT_CONFIG), [])
	model = solara.use_reactive(initial)
	path = solara.use_reactive(DEFAULT_CONFIG)
	collision_boxes = solara.use_reactive(_collision_boxes(initial))
	labels = solara.use_reactive(_labels(initial))
	distance_mode = solara.use_reactive(False)
	playing = solara.use_reactive(False)
	speed = solara.use_reactive("x1")
	error = solara.use_reactive(initial_error)
	frames = solara.use_reactive([])
	exits = solara.use_reactive([])
	frame_index = solara.use_reactive(0)
	computing = solara.use_reactive(False)
	progress = solara.use_reactive(0.0)
	preview = solara.use_reactive(None)

	def dark_theme():
		solara.lab.theme.dark = True

	solara.use_effect(dark_theme, [])

	def start():
		if initial is not None:
			precompute(initial)

	solara.use_effect(start, [])

	def precompute(new_model):
		key = (path.value, _modification_time(path.value))
		cached = _cache.get(key)
		if cached is not None:
			frames.set(cached[0])
			exits.set(cached[1])
			frame_index.set(0)
			computing.set(False)
			return
		frames.set([])
		exits.set([])
		frame_index.set(0)
		progress.set(0.0)
		preview.set(None)
		computing.set(True)

		def run():
			new_frames, new_exits = _precompute(new_model, progress.set, preview.set)
			_cache.clear()
			_cache[key] = (new_frames, new_exits)
			frames.set(new_frames)
			exits.set(new_exits)
			frame_index.set(0)
			computing.set(False)

		threading.Thread(target=run, daemon=True).start()

	def load():
		new, problem = _create_model(path.value, distance_mode.value)
		error.set(problem)
		if new is not None:
			model.set(new)
			collision_boxes.set(_collision_boxes(new))
			labels.set(_labels(new))
			precompute(new)

	def watch_config():
		stop = threading.Event()

		def loop():
			last = _modification_time(path.value)
			while not stop.wait(1.0):
				current = _modification_time(path.value)
				if current != last:
					last = current
					load()

		threading.Thread(target=loop, daemon=True).start()
		return stop.set

	solara.use_effect(watch_config, [path.value])

	def play():
		total = len(frames.value)
		if not playing.value or total < 2:
			return None
		stop = threading.Event()
		factor = SPEEDS[speed.value]
		period, steps_per_frame = _pace(model.value.time_step, factor)

		def loop():
			next_frame = time.perf_counter()
			while not stop.is_set():
				index = min(frame_index.value + steps_per_frame, total - 1)
				frame_index.set(index)
				if index >= total - 1:
					playing.set(False)
					return
				next_frame += period
				delay = next_frame - time.perf_counter()
				if delay > 0:
					stop.wait(delay)
				else:
					next_frame = time.perf_counter()

		threading.Thread(target=loop, daemon=True).start()
		return stop.set

	solara.use_effect(play, [playing.value, speed.value, id(frames.value)])

	def step_forward():
		frame_index.set(min(frame_index.value + 1, len(frames.value) - 1))

	def step_back():
		frame_index.set(max(frame_index.value - 1, 0))

	def seek(index):
		playing.set(False)
		frame_index.set(index)

	def restart():
		playing.set(False)
		load()

	def switch_distance_mode(enabled):
		distance_mode.set(enabled)
		restart()

	ready = len(frames.value) > 0 and not computing.value
	current = frames.value[frame_index.value] if ready else None
	at_start = not ready or frame_index.value <= 0
	at_end = not ready or frame_index.value >= len(frames.value) - 1
	time_step = model.value.time_step if model.value is not None else FRAME_PERIOD
	transition_ms = round(_pace(time_step, SPEEDS[speed.value])[0] * 1000)

	solara.Title("Store simulation")
	solara.Style("""
		.v-checkbox {
			--v-input-control-height: 40px;
		}
		.v-checkbox .v-input__details {
			display: none !important;
		}
	""")
	with solara.Columns([1, 3]):
		with solara.Column():
			with solara.Card("Controls"):
				with solara.Row():
					solara.Button("Pause" if playing.value else "Play",
								  icon_name="mdi-pause" if playing.value else "mdi-play",
								  on_click=lambda: playing.set(not playing.value),
								  disabled=at_end or not ready, color="primary")
					solara.Button("Back", icon_name="mdi-step-backward", on_click=step_back,
								  disabled=playing.value or at_start)
					solara.Button("Step", icon_name="mdi-step-forward", on_click=step_forward,
								  disabled=playing.value or at_end)
					solara.Button("Restart", icon_name="mdi-restart", on_click=restart)
				if ready:
					solara.SliderInt("Time", value=frame_index.value, min=0,
									 max=len(frames.value) - 1, on_value=seek)
				solara.Text("Playback speed")
				solara.ToggleButtonsSingle(value=speed, values=list(SPEEDS))
			with solara.Card("Configuration"):
				solara.Select("File", values=_config_files(), value=path, dense=True)
				solara.Checkbox(label="Collision boxes", value=collision_boxes)
				solara.Checkbox(label="Labels", value=labels)
				solara.Checkbox(label="Distance map (1 client)", value=distance_mode.value,
								on_value=switch_distance_mode)
				with solara.CardActions():
					solara.Button("Load", on_click=restart, text=True)
			with solara.Card("Information"):
				if current is not None:
					Information(model.value, current, exits.value, distance_mode.value)
		with solara.Column():
			if error.value and model.value is None:
				solara.Error(f"Invalid configuration: {error.value}. Fix the file, "
							 f"the page reloads by itself.")
			elif error.value:
				solara.Error(f"Invalid configuration, the last valid store is still shown. "
							 f"{error.value}")
			if computing.value:
				ComputingView(model.value, progress.value, preview.value)
			elif current is not None:
				StoreView(model.value, current.present, current.time, current.stocks, transition_ms,
						 collision_boxes.value, distance_mode.value, labels.value)


@solara.component
def Page():
	if PRECOMPUTE:
		PrecomputedPage()
	else:
		LivePage()
