"""Compose multiple tweet photos/GIF thumbnails into one grid image."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO


class CollageError(Exception):
    """Pillow is unavailable or the images could not be composed."""


@dataclass(frozen=True, slots=True)
class _Cell:
    index: int
    row: int
    col: int
    row_span: int = 1
    columns_in_row: int = 1


@dataclass(frozen=True, slots=True)
class _Layout:
    columns: int
    rows: int
    cells: tuple[_Cell, ...]


def _cells(indices: range, row: int, columns: int) -> list[_Cell]:
    return [
        _Cell(index=index, row=row, col=position, columns_in_row=columns)
        for position, index in enumerate(indices)
    ]


def layout_for(count: int) -> _Layout:
    """Return the layout used by the collage.

    * 2: 1x2 side by side
    * 3: left 1 large, right 2/3 stacked
    * 4: 2x2 grid
    * 5: top 2, bottom 3
    * 6: 3x2 grid
    * 7: top 3, bottom 4
    * 8: 4x2 grid
    * 9: 3x3 grid (九宫格)
    """
    if count <= 1:
        return _Layout(1, 1, (_Cell(index=0, row=0, col=0, columns_in_row=1),))
    if count == 2:
        return _Layout(2, 1, tuple(_cells(range(2), 0, 2)))
    if count == 3:
        return _Layout(
            2,
            2,
            (
                _Cell(index=0, row=0, col=0, row_span=2, columns_in_row=2),
                _Cell(index=1, row=0, col=1, columns_in_row=2),
                _Cell(index=2, row=1, col=1, columns_in_row=2),
            ),
        )
    if count == 4:
        return _Layout(
            2,
            2,
            tuple(_cells(range(2), 0, 2)) + tuple(_cells(range(2, 4), 1, 2)),
        )
    if count == 5:
        return _Layout(
            3,
            2,
            tuple(_cells(range(2), 0, 2)) + tuple(_cells(range(2, 5), 1, 3)),
        )
    if count == 6:
        return _Layout(
            3,
            2,
            tuple(_cells(range(3), 0, 3)) + tuple(_cells(range(3, 6), 1, 3)),
        )
    if count == 7:
        return _Layout(
            4,
            2,
            tuple(_cells(range(3), 0, 3)) + tuple(_cells(range(3, 7), 1, 4)),
        )
    if count == 8:
        return _Layout(
            4,
            2,
            tuple(_cells(range(4), 0, 4)) + tuple(_cells(range(4, 8), 1, 4)),
        )
    return _Layout(
        3,
        3,
        tuple(_cells(range(3), 0, 3))
        + tuple(_cells(range(3, 6), 1, 3))
        + tuple(_cells(range(6, 9), 2, 3)),
    )


def make_collage(
    images: list[bytes],
    *,
    cell_size: int = 512,
    gap: int = 8,
    fit: str = "cover",
    background: str = "#111111",
    badges: list[str] | None = None,
) -> bytes:
    """Compose *images* in order and return JPEG bytes."""
    if len(images) < 2:
        raise CollageError("拼图至少需要两张图片")
    try:
        from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps
    except ImportError as exc:  # pragma: no cover - dependency path
        raise CollageError("未安装 Pillow，无法拼图") from exc

    cell = max(64, int(cell_size))
    gap = max(0, int(gap))
    mode = "contain" if str(fit).lower() == "contain" else "cover"
    try:
        bg = ImageColor.getrgb(str(background or "#111111"))
    except ValueError:
        bg = (17, 17, 17)

    layout = layout_for(len(images))
    width = layout.columns * cell + (layout.columns + 1) * gap
    height = layout.rows * cell + (layout.rows + 1) * gap
    inner_width = width - 2 * gap
    canvas = Image.new("RGB", (width, height), bg[:3])

    for spec in layout.cells:
        if spec.index >= len(images):
            break
        try:
            with Image.open(BytesIO(images[spec.index])) as opened:
                image = ImageOps.exif_transpose(opened)
                if image.mode in ("RGBA", "LA"):
                    rgba = image.convert("RGBA")
                    base = Image.new("RGB", rgba.size, bg[:3])
                    base.paste(rgba, mask=rgba.getchannel("A"))
                    image = base
                else:
                    image = image.convert("RGB")
        except Exception as exc:  # noqa: BLE001
            raise CollageError(f"无法读取第 {spec.index + 1} 张图片：{exc}") from exc

        row_width = (
            inner_width - (spec.columns_in_row - 1) * gap
        ) / spec.columns_in_row
        target_w = max(1, int(round(row_width)))
        target_h = spec.row_span * cell + (spec.row_span - 1) * gap
        x = gap + spec.col * (target_w + gap)
        y = gap + spec.row * (cell + gap)

        if mode == "cover":
            tile = ImageOps.fit(
                image,
                (target_w, target_h),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5),
            )
        else:
            image.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
            tile = Image.new("RGB", (target_w, target_h), bg[:3])
            tile.paste(
                image,
                ((target_w - image.width) // 2, (target_h - image.height) // 2),
            )

        badge = ""
        if badges and spec.index < len(badges):
            badge = str(badges[spec.index] or "").strip()
        if badge:
            draw = ImageDraw.Draw(tile)
            try:
                font = ImageFont.load_default(size=18)
            except TypeError:  # Pillow < 10.1
                font = ImageFont.load_default()
            bbox = draw.textbbox((0, 0), badge, font=font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            pad = 8
            badge_w = text_w + pad * 2
            badge_h = text_h + pad * 2
            left = 10
            top = max(10, tile.height - badge_h - 10)
            draw.rounded_rectangle(
                [left, top, left + badge_w, top + badge_h],
                radius=6,
                fill=(0, 0, 0),
            )
            draw.text(
                (left + pad - bbox[0], top + pad - bbox[1]),
                badge,
                font=font,
                fill=(255, 255, 255),
            )
        canvas.paste(tile, (x, y))

    buffer = BytesIO()
    try:
        canvas.save(buffer, format="JPEG", quality=92, optimize=True)
    except Exception as exc:  # noqa: BLE001
        raise CollageError(f"保存拼图失败：{exc}") from exc
    return buffer.getvalue()
