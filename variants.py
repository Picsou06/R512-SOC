import argparse
import copy
from pathlib import Path

from simulation.config import load_config, save_config

AISLE_WIDTHS = (1.5, 2.5, 3.0)
SHELF_ROWS = (1, 3, 4)
LIMITED_RESOURCE = "TOILET_PAPER"
RESOURCE_POSITIONS = {
	"entrance": ("shelf_1", "right"),
	"center": ("shelf_5", "right"),
	"far": ("shelf_12", "right"),
	"exit": ("shelf_11", "right"),
}
PARAMETERS = {
	"aisle_width": ("aisle width", "m"),
	"shelf_rows": ("shelf rows (cross aisles + 1)", "rows"),
	"resource_position": ("position of the limited resource", ""),
}


def _shelves(config):
	return [w for w in config["walls"] if w["type"] == "shelf"]


def shelf_grid(config):
	shelves = _shelves(config)
	xs = sorted({w["x"] for w in shelves})
	ys = sorted({w["y"] for w in shelves})
	width, height = shelves[0]["width"], shelves[0]["height"]
	if (len(shelves) != len(xs) * len(ys) or len(xs) < 2
			or any((w["width"], w["height"]) != (width, height) for w in shelves)):
		raise ValueError("the shelves do not form a regular grid")
	return {
		"columns": len(xs),
		"rows": len(ys),
		"shelf_width": width,
		"shelf_height": height,
		"aisle": round(xs[1] - xs[0] - width, 9),
		"cross_aisle": round(ys[1] - ys[0] - height, 9) if len(ys) > 1 else 0.0,
		"center": ((xs[0] + xs[-1] + width) / 2, (ys[0] + ys[-1] + height) / 2),
	}


def _block(grid):
	width = grid["columns"] * grid["shelf_width"] + (grid["columns"] - 1) * grid["aisle"]
	height = grid["rows"] * grid["shelf_height"] + (grid["rows"] - 1) * grid["cross_aisle"]
	return grid["center"][0] - width / 2, grid["center"][1] - height / 2, width, height


def _place(grid):
	x0, y0, _, _ = _block(grid)
	shelves = {}
	for c in range(grid["columns"]):
		for r in range(grid["rows"]):
			shelves[(c, r)] = {
				"id": f"shelf_{c * grid['rows'] + r + 1}", "type": "shelf",
				"x": round(x0 + c * (grid["shelf_width"] + grid["aisle"]), 9),
				"y": round(y0 + r * (grid["shelf_height"] + grid["cross_aisle"]), 9),
				"width": grid["shelf_width"], "height": grid["shelf_height"],
			}
	return shelves


def _side(resource, shelf):
	if abs(resource["x"] - shelf["x"]) < 1e-9:
		return "left"
	if abs(resource["x"] - (shelf["x"] + shelf["width"])) < 1e-9:
		return "right"
	raise ValueError(f"resource {resource['id']}: only the left and right faces of a shelf are "
					 f"supported")


def _attached_lanes(config):
	shelves = {w["id"]: w for w in _shelves(config)}
	lanes = {}
	for zone in (w for w in config["walls"] if w["type"] == "one_way"):
		for resource in config["resources"]:
			shelf = shelves[resource["shelf"]]
			side = _side(resource, shelf)
			edge = zone["x"] if side == "right" else zone["x"] + zone["width"]
			if (abs(edge - resource["x"]) < 1e-9 and abs(zone["y"] - shelf["y"]) < 1e-9
					and abs(zone["height"] - shelf["height"]) < 1e-9):
				lanes[zone["id"]] = resource["id"]
	return lanes


def _follow(config, lanes, aisle):
	shelves = {w["id"]: w for w in _shelves(config)}
	resources = {r["id"]: r for r in config["resources"]}
	for zone in config["walls"]:
		if zone.get("id") not in lanes:
			continue
		resource = resources[lanes[zone["id"]]]
		shelf = shelves[resource["shelf"]]
		zone["x"] = resource["x"] if _side(resource, shelf) == "right" else round(resource["x"] - aisle, 9)
		zone["width"] = aisle
		zone["y"], zone["height"] = shelf["y"], shelf["height"]


def relayout(base, **changes):
	config = copy.deepcopy(base)
	old = shelf_grid(base)
	new = {**old, **changes}
	if new["rows"] > 1 and not new["cross_aisle"]:
		new["cross_aisle"] = new["aisle"]
	old_shelves = _place(old)
	position = {s["id"]: key for key, s in old_shelves.items()}
	if {w["id"] for w in _shelves(base)} != set(position):
		raise ValueError("the shelves must be numbered column by column from the bottom left")
	new_shelves = _place(new)
	lanes = _attached_lanes(base)

	_, old_y0, _, old_height = _block(old)
	_, new_y0, _, new_height = _block(new)
	for resource in config["resources"]:
		old_shelf = next(w for w in _shelves(base) if w["id"] == resource["shelf"])
		side = _side(resource, old_shelf)
		column, row = position[resource["shelf"]]
		if new["rows"] == old["rows"]:
			shelf = new_shelves[(column, row)]
			y = shelf["y"] + (resource["y"] - old_shelf["y"]) / old["shelf_height"] * new["shelf_height"]
		else:
			target = new_y0 + (resource["y"] - old_y0) / old_height * new_height
			shelf = min((new_shelves[(column, r)] for r in range(new["rows"])),
						key=lambda s: max(s["y"] - target, target - s["y"] - s["height"], 0.0))
			inside = shelf["y"] <= target <= shelf["y"] + shelf["height"]
			y = target if inside else shelf["y"] + shelf["height"] / 2
		resource["shelf"] = shelf["id"]
		resource["x"] = shelf["x"] if side == "left" else round(shelf["x"] + shelf["width"], 9)
		resource["y"] = round(y, 9)

	first = next(i for i, w in enumerate(config["walls"]) if w["type"] == "shelf")
	others = [w for w in config["walls"] if w["type"] != "shelf"]
	config["walls"] = others[:first] + list(new_shelves.values()) + others[first:]
	_follow(config, lanes, new["aisle"])
	return config


def move_resource(base, resource_id, shelf_id, side):
	config = copy.deepcopy(base)
	lanes = _attached_lanes(base)
	shelf = next(w for w in _shelves(config) if w["id"] == shelf_id)
	resource = next(r for r in config["resources"] if r["id"] == resource_id)
	resource["shelf"] = shelf_id
	resource["x"] = shelf["x"] if side == "left" else round(shelf["x"] + shelf["width"], 9)
	resource["y"] = round(shelf["y"] + shelf["height"] / 2, 9)
	_follow(config, lanes, shelf_grid(base)["aisle"])
	return config


def generate(base_path, aisle_widths=AISLE_WIDTHS, shelf_rows=SHELF_ROWS,
			 positions=tuple(RESOURCE_POSITIONS), resource=LIMITED_RESOURCE):
	base = load_config(base_path)
	variants = []
	for width in aisle_widths:
		variants.append(("aisle_width", width, f"aisle_{width:g}", relayout(base, aisle=width, cross_aisle=width)))
	for rows in shelf_rows:
		grid = shelf_grid(base)
		_, _, _, block_height = _block(grid)
		height = (block_height - (rows - 1) * grid["cross_aisle"]) / rows
		variants.append(("shelf_rows", rows, f"rows_{rows}",
						 relayout(base, rows=rows, shelf_height=round(height, 9))))
	for name in positions:
		shelf_id, side = RESOURCE_POSITIONS[name]
		variants.append(("resource_position", name, f"resource_{name}",
						 move_resource(base, resource, shelf_id, side)))
	for _, _, name, config in variants:
		config["name"] = f"{base['name']}_{name}"
	return variants


def reference_values(base_path):
	grid = shelf_grid(load_config(base_path))
	return {"aisle_width": grid["aisle"], "shelf_rows": grid["rows"], "resource_position": "reference"}


def main():
	parser = argparse.ArgumentParser(
		description="Writes the variants of a config where a single parameter changes: width of "
					"the aisles between shelves, number of shelf rows (so of cross aisles), "
					"position of the limited resource.")
	parser.add_argument("config", nargs="?", default="configs/reference.json",
						help="base config (default: configs/reference.json)")
	parser.add_argument("--aisle-widths", type=float, nargs="*", default=AISLE_WIDTHS,
						help="width of every aisle between shelves, in m")
	parser.add_argument("--shelf-rows", type=int, nargs="*", default=SHELF_ROWS,
						help="number of shelf rows, the shelf block keeping its height")
	parser.add_argument("--positions", nargs="*", default=list(RESOURCE_POSITIONS),
						choices=list(RESOURCE_POSITIONS), help="positions of the limited resource")
	parser.add_argument("--resource", default=LIMITED_RESOURCE, help="resource that is moved")
	parser.add_argument("--output", default="configs/variants", help="folder of the variants")
	args = parser.parse_args()

	variants = generate(args.config, args.aisle_widths, args.shelf_rows, args.positions, args.resource)
	for _, _, name, config in variants:
		path = Path(args.output) / f"{name}.json"
		save_config(config, path)
		print(f"Variant saved: {path}")


if __name__ == "__main__":
	main()
