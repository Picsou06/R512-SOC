import math
from html import escape

import numpy as np
from contourpy import contour_generator

from simulation.config import DIRECTIONS, EXIT_TYPES, door_interval
from simulation.geometry import GRID_STEP
from simulation.visualization import (
	CHECKOUT_BELT, CHECKOUT_CLOSED, CHECKOUT_OPEN, DOOR_COLORS, FLOOR, GLASS_EDGE,
	ONE_WAY, ONE_WAY_ARROW, RESOURCE, RESOURCE_EDGE, SHELF, SHELF_EDGE, SHELF_LINE, STATE_COLORS,
	TEXT, TILE, WALL, _solid_segments,
)

MARGIN = 1.5
DISTANCE_WINDOW = 6.0
WANTED_ARROW = "#00b8d4"
CELL_PRICE = "#b71c1c"
WAVE = "#e53935"
WAVE_SPACING = 0.4
WAVE_THICKNESS = 0.03
RESOURCE_HOVER_RADIUS = 0.7
DOOR_HOVER_THICKNESS = 1.0


class Frame:

	def __init__(self, config):
		self.width = config["store"]["width"]
		self.height = config["store"]["height"]
		self.view_width = self.width + 2 * MARGIN
		self.view_height = self.height + 2 * MARGIN

	def x(self, x):
		return round(x + MARGIN, 3)

	def y(self, y):
		return round(self.height + MARGIN - y, 3)

	@property
	def view_box(self):
		return f"0 0 {self.view_width:g} {self.view_height:g}"


def store_svg(config, stocks):
	f = Frame(config)
	w, h = f.width, f.height
	parts = [
		"<defs>"
		'<pattern id="tiles" width="1" height="1" patternUnits="userSpaceOnUse">'
		f'<path d="M 1 0 L 0 0 0 1" fill="none" stroke="{TILE}" stroke-width="0.04"/>'
		"</pattern>"
		'<filter id="shadow" x="-20%" y="-20%" width="140%" height="140%">'
		'<feDropShadow dx="0.1" dy="0.1" stdDeviation="0.08" flood-opacity="0.25"/>'
		"</filter>"
		"</defs>",
		f'<rect x="{f.x(0)}" y="{f.y(h)}" width="{w}" height="{h}" fill="{FLOOR}"/>',
		f'<rect x="{f.x(0)}" y="{f.y(h)}" width="{w}" height="{h}" fill="url(#tiles)"/>',
	]

	for zone in config["walls"]:
		if zone["type"] == "wall":
			parts.append(_rect(f, zone, WALL, None, 0.05))
		elif zone["type"] == "one_way":
			parts.append(_one_way_svg(f, zone))

	for shelf in (z for z in config["walls"] if z["type"] == "shelf"):
		parts.append(_rect(f, shelf, SHELF, SHELF_EDGE, 0.15))
		vertical = shelf["height"] >= shelf["width"]
		length = shelf["height"] if vertical else shelf["width"]
		n = int(length // 0.8)
		for i in range(1, n):
			if vertical:
				yy = shelf["y"] + i * shelf["height"] / n
				parts.append(_line(f, shelf["x"] + 0.12, yy, shelf["x"] + shelf["width"] - 0.12, yy,
								   SHELF_LINE, 0.05))
			else:
				xx = shelf["x"] + i * shelf["width"] / n
				parts.append(_line(f, xx, shelf["y"] + 0.12, xx, shelf["y"] + shelf["height"] - 0.12,
								   SHELF_LINE, 0.05))

	for checkout in config.get("checkouts", []):
		color = CHECKOUT_OPEN if checkout["open"] else CHECKOUT_CLOSED
		parts.append(_rect(f, checkout, color, CHECKOUT_BELT, 0.12))
		belt = {"x": checkout["x"] + checkout["width"] * 0.3, "y": checkout["y"] + 0.25,
				"width": checkout["width"] * 0.4, "height": checkout["height"] * 0.55}
		parts.append(_rect(f, belt, CHECKOUT_BELT if checkout["open"] else "#8a9aa8", None, 0,
						   shadow=False))
		parts.append(_text(f, checkout["x"] + checkout["width"] / 2, checkout["y"] - 0.45,
						   checkout["id"].split("_")[-1], 0.42, bold=True))

	sides = {
		"bottom": ((0, 0), (1, 0), w),
		"top": ((0, h), (1, 0), w),
		"left": ((0, 0), (0, 1), h),
		"right": ((w, 0), (0, 1), h),
	}
	for side, ((ox, oy), (dx, dy), length) in sides.items():
		openings = [door_interval(d) for d in config["doors"] if d["wall"] == side]
		for start, end in _solid_segments(length, openings):
			parts.append(_line(f, ox + dx * start, oy + dy * start, ox + dx * end, oy + dy * end,
							   WALL, 0.35, cap="square"))

	for door in config["doors"]:
		(ox, oy), (dx, dy), _ = sides[door["wall"]]
		start, end = door_interval(door)
		a = (ox + dx * start, oy + dy * start)
		b = (ox + dx * end, oy + dy * end)
		color = DOOR_COLORS[door["type"]]
		parts.append(_line(f, *a, *b, color, 0.4, opacity=0.9))
		parts.append(_line(f, *a, *b, "white", 0.07, dashes="0.2 0.2"))
		for bx, by in (a, b):
			parts.append(f'<circle cx="{f.x(bx)}" cy="{f.y(by)}" r="0.12" fill="{GLASS_EDGE}"/>')

	shelves = {z["id"]: z for z in config["walls"] if z["type"] == "shelf"}
	for resource in config["resources"]:
		parts.append(_resource_svg(f, resource, shelves[resource["shelf"]], stocks[resource["id"]]))

	return "".join(parts)


def trajectories_svg(model, frame, time):
	parts = []
	for client in model.clients:
		points = [p for p in client.trajectory if p[0] <= time]
		if len(points) < 2:
			continue
		points = points[::2] + points[-1:]
		trace = "M " + " L ".join(f"{frame.x(p[1])} {frame.y(p[2])}" for p in points)
		color = STATE_COLORS.get(_state_at(client, time), "#888888")
		parts.append(f'<path d="{trace}" fill="none" stroke="{color}" stroke-width="0.1" '
					 f'stroke-opacity="0.7" stroke-linejoin="round" stroke-dasharray="0.25 0.15"/>')
	return "".join(parts)


def _state_at(client, time):
	state = client.log[0][1]
	for t, s in client.log:
		if t > time:
			break
		state = s
	return state


def distance_window(frame, point):
	width = DISTANCE_WINDOW
	height = width * frame.view_height / frame.view_width
	x = min(max(frame.x(point[0]) - width / 2, 0), frame.view_width - width)
	y = min(max(frame.y(point[1]) - height / 2, 0), frame.view_height - height)
	return x, y, width, height


def distance_map_svg(field, frame, window):
	wx, wy, ww, wh = window
	h = GRID_STEP
	ny, nx = field.d.shape
	x0, x1 = wx - MARGIN, wx + ww - MARGIN
	y0, y1 = frame.height + MARGIN - wy - wh, frame.height + MARGIN - wy
	rows = range(max(0, int(y0 / h)), min(ny, int(y1 / h) + 1))
	columns = range(max(0, int(x0 / h)), min(nx, int(x1 / h) + 1))
	visible = field.d[rows.start:rows.stop, columns.start:columns.stop]
	finite = visible[np.isfinite(visible)]
	low, high = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
	parts = []
	for i in rows:
		for j in columns:
			x, y = frame.x(j * h), frame.y((i + 1) * h)
			if not field.free[i, j]:
				parts.append(f'<rect x="{x}" y="{y}" width="{h}" height="{h}" fill="#37474f" '
							 f'opacity="0.35"/>')
				continue
			value = field.d[i, j]
			if math.isinf(value):
				fill, label = "#9e9e9e", "∞"
			else:
				t = (value - low) / max(high - low, 1e-9)
				fill, label = f"hsl({120 + 120 * t:.0f}, 70%, 55%)", f"{value:.1f}"
			parts.append(f'<rect x="{x}" y="{y}" width="{h}" height="{h}" fill="{fill}" '
						 f'fill-opacity="0.5" stroke="white" stroke-width="0.008"/>')
			for offset, size, color, content in ((0.32, 0.3, TEXT, label),
												 (0.72, 0.26, CELL_PRICE, f"×{field.cost[i, j]:.1f}")):
				parts.append(f'<text x="{round(x + h / 2, 3)}" y="{round(y + h * offset, 3)}" '
							 f'font-size="{h * size:.3f}" fill="{color}" text-anchor="middle" '
							 f'dominant-baseline="middle" font-family="Roboto, Arial, sans-serif">'
							 f'{content}</text>')
	return "".join(parts)


def distance_focus_svg(field, frame, position):
	h = GRID_STEP
	ny, nx = field.d.shape
	i, j = field.cell(position)
	neighbors = [(i + di, j + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)
				 if (di, dj) != (0, 0) and 0 <= i + di < ny and 0 <= j + dj < nx]
	lowest = min(neighbors, key=lambda c: field.d[c])
	parts = []
	for (ci, cj), style in (((i, j), 'stroke-width="0.04"'),
							(lowest, 'stroke-width="0.03" stroke-dasharray="0.05 0.03"')):
		parts.append(f'<rect x="{frame.x(cj * h)}" y="{frame.y((ci + 1) * h)}" width="{h}" '
					 f'height="{h}" fill="none" stroke="{TEXT}" {style}/>')
	wanted = field.direction(position)
	if wanted is not None:
		start = np.asarray(position, dtype=float)
		end = start + 0.8 * wanted
		side = 0.08 * np.array([-wanted[1], wanted[0]])
		left, right = end - 0.15 * wanted + side, end - 0.15 * wanted - side
		parts.append(_line(frame, *start, *end, WANTED_ARROW, 0.05))
		head = " ".join(f"{frame.x(px)},{frame.y(py)}" for px, py in (end, left, right))
		parts.append(f'<polygon points="{head}" fill="{WANTED_ARROW}"/>')
	return "".join(parts)


def hover_targets(model, frame):
	config = model.config
	targets = {}
	for resource in config["resources"]:
		attributes = {"cx": frame.x(resource["x"]), "cy": frame.y(resource["y"]),
					  "r": RESOURCE_HOVER_RADIUS, "fill": "transparent"}
		targets[f"product {resource['id']}"] = ("circle", attributes,
												lambda r=resource: model.product_field(r))
	for checkout in config.get("checkouts", []):
		if checkout["open"]:
			attributes = {"x": frame.x(checkout["x"]), "y": frame.y(checkout["y"] + checkout["height"]),
						  "width": checkout["width"], "height": checkout["height"], "fill": "transparent"}
			targets[f"checkout {checkout['id']}"] = ("rect", attributes,
													 lambda c=checkout: model.checkout_field(c))
	for door in config["doors"]:
		if door["type"] in EXIT_TYPES:
			start, end = door_interval(door)
			(xa, ya), (xb, yb) = {
				"bottom": ((start, 0), (end, 0)),
				"top": ((start, frame.height), (end, frame.height)),
				"left": ((0, start), (0, end)),
				"right": ((frame.width, start), (frame.width, end)),
			}[door["wall"]]
			attributes = {"x1": frame.x(xa), "y1": frame.y(ya), "x2": frame.x(xb), "y2": frame.y(yb),
						  "stroke": "transparent", "stroke-width": DOOR_HOVER_THICKNESS}
			targets[f"door {door['name']}"] = ("line", attributes, model.exit_field)
	return targets


def waves_svg(field, frame):
	ny, nx = field.d.shape
	distances = np.ma.masked_invalid(field.d)
	lines = contour_generator((np.arange(nx) + 0.5) * GRID_STEP, (np.arange(ny) + 0.5) * GRID_STEP, distances)
	parts = []
	for level in np.arange(WAVE_SPACING, distances.max(), WAVE_SPACING):
		for line in lines.lines(level):
			parts.append("M" + "L".join(f"{frame.x(x)} {frame.y(y)}" for x, y in line))
	return (f'<path d="{"".join(parts)}" fill="none" stroke="{WAVE}" stroke-width="{WAVE_THICKNESS}" '
			f'stroke-opacity="0.75"/>')


def collision_boxes_svg(obstacles, frame):
	style = ('fill="none" stroke="#ff1744" stroke-width="0.04" stroke-dasharray="0.12 0.08" '
			 'opacity="0.9"')
	return "".join(f'<circle cx="{frame.x(cx)}" cy="{frame.y(cy)}" '
				   f'r="{obstacles.ball_radius}" {style}/>'
				   for cx, cy in obstacles.balls)


def _one_way_svg(f, zone):
	sx, sy = DIRECTIONS[zone["direction"]]
	px, py = -sy, sx
	cx, cy = zone["x"] + zone["width"] / 2, zone["y"] + zone["height"] / 2
	tip = (cx + sx * 0.45, cy + sy * 0.45)
	base = (cx - sx * 0.25, cy - sy * 0.25)
	points = [tip, (base[0] + px * 0.3, base[1] + py * 0.3), (base[0] - px * 0.3, base[1] - py * 0.3)]
	arrow = " ".join(f"{f.x(x)},{f.y(y)}" for x, y in points)
	return (_rect(f, zone, ONE_WAY, None, 0.05, shadow=False).replace("/>", ' opacity="0.55"/>')
			+ f'<polygon points="{arrow}" fill="{ONE_WAY_ARROW}" opacity="0.9"/>')


def _resource_svg(f, resource, shelf, stock):
	x, y = resource["x"], resource["y"]
	x0, y0 = shelf["x"], shelf["y"]
	x1, y1 = x0 + shelf["width"], y0 + shelf["height"]
	if abs(x - x0) < 1e-9 or abs(x - x1) < 1e-9:
		face = (x, max(y0, y - 0.6), x, min(y1, y + 0.6))
	else:
		face = (max(x0, x - 0.6), y, min(x1, x + 0.6), y)
	label = f"{resource['id'].replace('_', ' ')} · stock {stock}"
	tx, ty = (x0 + x1) / 2, y1 + 1.6
	label_width = 0.24 * len(label) + 0.5
	return (
		_line(f, x, y, tx, ty - 0.35, RESOURCE_EDGE, 0.05)
		+ _line(f, *face, RESOURCE, 0.3)
		+ f'<circle cx="{f.x(x)}" cy="{f.y(y)}" r="0.7" fill="{RESOURCE}" opacity="0.2"/>'
		+ f'<polygon points="{_star(f.x(x), f.y(y), 0.42, 0.18)}" fill="{RESOURCE}" '
		  f'stroke="{RESOURCE_EDGE}" stroke-width="0.05"/>'
		+ f'<rect x="{f.x(tx - label_width / 2)}" y="{f.y(ty + 0.35)}" width="{label_width:.2f}" '
		  f'height="0.7" rx="0.15" fill="white" stroke="{RESOURCE}" stroke-width="0.05"/>'
		+ _text(f, tx, ty, label, 0.4)
	)


def _star(cx, cy, outer, inner):
	points = []
	for i in range(10):
		radius = outer if i % 2 == 0 else inner
		angle = -math.pi / 2 + i * math.pi / 5
		points.append(f"{cx + radius * math.cos(angle):.3f},{cy + radius * math.sin(angle):.3f}")
	return " ".join(points)


def _rect(f, zone, fill, edge, rounding, shadow=True):
	outline = f' stroke="{edge}" stroke-width="0.06"' if edge else ""
	effect = ' filter="url(#shadow)"' if shadow else ""
	return (f'<rect x="{f.x(zone["x"])}" y="{f.y(zone["y"] + zone["height"])}" '
			f'width="{zone["width"]}" height="{zone["height"]}" rx="{rounding}" '
			f'fill="{fill}"{outline}{effect}/>')


def _line(f, xa, ya, xb, yb, color, thickness, cap="round", dashes=None, opacity=1):
	extra = f' stroke-dasharray="{dashes}"' if dashes else ""
	return (f'<line x1="{f.x(xa)}" y1="{f.y(ya)}" x2="{f.x(xb)}" y2="{f.y(yb)}" stroke="{color}" '
			f'stroke-width="{thickness}" stroke-linecap="{cap}" opacity="{opacity}"{extra}/>')


def _text(f, x, y, content, size, bold=False):
	weight = ' font-weight="bold"' if bold else ""
	return (f'<text x="{f.x(x)}" y="{f.y(y)}" font-size="{size}" fill="{TEXT}" '
			f'text-anchor="middle" dominant-baseline="middle" '
			f'font-family="Roboto, Arial, sans-serif"{weight}>{escape(content)}</text>')
