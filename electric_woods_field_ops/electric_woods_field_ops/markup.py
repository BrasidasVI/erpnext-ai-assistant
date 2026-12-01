"""Photo marks use fractions of the upright image dimensions to survive resizing."""
import json
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont, ImageOps
from .validation import fail

COLORS = {"#e53935", "#ffd600", "#00a6ff", "#ffffff", "#111111"}


def point(value):
	return isinstance(value, list) and len(value) == 2 and all(type(v) in (int, float) and 0 <= v <= 1 for v in value)


def parse_marks(raw):
	if not raw:
		return []
	if len(raw) > 500_000:
		fail("This photo has too many marks.")
	try:
		marks = json.loads(raw)
	except ValueError:
		fail("Invalid photo markup.")
	if not isinstance(marks, list) or len(marks) > 200:
		fail("A photo can have up to 200 marks.")
	for mark in marks:
		if not isinstance(mark, dict) or mark.get("color") not in tuple(COLORS):
			fail("Choose a photo markup color.")
		if mark.get("tool") == "pen":
			points = mark.get("points")
			if not isinstance(points, list) or not 1 <= len(points) <= 4000 or not all(map(point, points)):
				fail("Invalid pen stroke.")
		elif mark.get("tool") == "text":
			text = mark.get("text")
			if not point(mark.get("at")) or not isinstance(text, str) or not text.strip() or len(text) > 100 or not text.isprintable():
				fail("Enter a single photo label of up to 100 characters.")
		else:
			fail("Choose pen or text.")
	return marks


def marked_image(content, marks):
	with Image.open(BytesIO(content)) as source:
		image = ImageOps.exif_transpose(source).convert("RGBA")
	image.thumbnail((2048, 2048))
	draw = ImageDraw.Draw(image)
	w, h = image.size
	scale = min(w, h)
	stroke = max(1, round(scale * 0.009))
	font = ImageFont.truetype("DejaVuSans.ttf", max(1, round(scale * 0.05)))
	for mark in marks:
		color = mark["color"]
		if mark["tool"] == "text":
			x, y = mark["at"]
			draw.text((x*w, y*h), mark["text"], fill=color, font=font, anchor="lt")
		else:
			points = [(round(x*(w-1)), round(y*(h-1))) for x,y in mark["points"]]
			draw.line(points, fill=color, width=stroke, joint="curve")
			for x,y in (points[0], points[-1]):
				r = stroke / 2
				draw.ellipse((x-r,y-r,x+r,y+r), fill=color)
	output = BytesIO()
	image.save(output, format="PNG")
	return output.getvalue()
