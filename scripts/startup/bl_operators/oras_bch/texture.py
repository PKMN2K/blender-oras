# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Convert Blender's scene-linear image pixels to PICA tiled texture data."""

import numpy as np

from .bch import Texture

FORMATS = {'RGBA8': 0, 'RGB8': 1, 'RGBA5551': 2, 'RGB565': 3, 'RGBA4': 4,
           'ETC1': 12, 'ETC1A4': 13}
BITS = {0: 32, 1: 24, 2: 16, 3: 16, 4: 16, 12: 4, 13: 8}
MODIFIERS = np.array([(2, 8), (5, 17), (9, 29), (13, 42), (18, 60),
                      (24, 80), (33, 106), (47, 183)], dtype=np.int32)
MODIFIERS = np.concatenate([MODIFIERS, -MODIFIERS], axis=1)


def _etc_split(blocks, flip):
    # Search all 8 ETC1 intensity tables for both sub-blocks in individual mode.
    # The first dimension is batched to keep peak memory independent of image size.
    count = len(blocks)
    if not flip:
        blocks = blocks.transpose(0, 2, 1, 3)
    pixels = blocks.reshape(count * 2, 8, 3).astype(np.int32)
    bases = (pixels.sum(1, dtype=np.int32) + 68) // 136
    palette = np.clip(bases[:, None, None, :] * 17 + MODIFIERS[None, :, :, None], 0, 255)
    diff = pixels[:, None, :, None, :] - palette[:, :, None, :, :]
    errors = np.einsum('btipc,btipc->btip', diff, diff)
    score = errors.min(3).sum(2)
    table = np.argmin(score, axis=1)
    rows = np.arange(len(pixels))
    selectors = errors[rows, table].argmin(2).reshape(count, 4, 4)
    if flip:
        selectors = selectors.transpose(0, 2, 1)
    selectors = selectors.reshape(count, 16).astype(np.uint32)
    shifts = np.arange(16, dtype=np.uint32)
    indices = np.bitwise_or.reduce(((selectors & 1) | ((selectors & 2) << 15)) << shifts, axis=1)
    rgb = (bases[::2] << 4) | bases[1::2]
    control = (table[::2] << 5) | (table[1::2] << 2) | int(flip)
    header = (rgb[:, 0] << 24) | (rgb[:, 1] << 16) | (rgb[:, 2] << 8) | control
    # CTR uses little-endian 64-bit blocks, selectors first.
    data = np.stack([indices, header], axis=1).astype('<u4').view(np.uint8)
    return score[rows, table].reshape(count, 2).sum(1), data


def _etc(tiles, alpha):
    blocks = tiles.reshape(-1, 2, 4, 2, 4, 4).transpose(0, 1, 3, 2, 4, 5).reshape(-1, 4, 4, 4)
    out = bytearray()
    for first in range(0, len(blocks), 512):
        part = blocks[first:first + 512]
        score, color = _etc_split(part[..., :3], False)
        other, horizontal = _etc_split(part[..., :3], True)
        color[other < score] = horizontal[other < score]
        if alpha:
            a = part[..., 3].transpose(0, 2, 1).reshape(-1, 16)
            nibbles = ((a.astype(np.uint16) + 8) // 17).astype(np.uint8)
            packed = nibbles[:, ::2] | (nibbles[:, 1::2] << 4)
            color = np.concatenate((packed, color), axis=1)
        out.extend(color.tobytes())
    return bytes(out)


def encode_pixels(rgba, fmt):
    """Input is uint8 RGBA with the top scanline first."""
    h, w, _ = rgba.shape
    if any(n < 8 or n > 1024 or n & (n - 1) for n in (w, h)):
        raise ValueError(f"Texture {w}×{h} requires power-of-two sides from 8 to 1024")
    tiles = rgba.reshape(h // 8, 8, w // 8, 8, 4).transpose(0, 2, 1, 3, 4)
    if fmt in (12, 13):
        return _etc(tiles, fmt == 13)
    # Interleave the three local x and y bits within each Morton tile.
    i = np.arange(64)
    x = (i & 1) | ((i >> 1) & 2) | ((i >> 2) & 4)
    y = ((i >> 1) & 1) | ((i >> 2) & 2) | ((i >> 3) & 4)
    pix = tiles[:, :, y, x, :].reshape(-1, 4)
    if fmt in (0, 1):
        return pix[:, 3 - fmt::-1].tobytes()
    r, g, b, a = pix.astype(np.uint16).T
    if fmt == 2:
        words = ((r >> 3) << 11) | ((g >> 3) << 6) | ((b >> 3) << 1) | (a >> 7)
    elif fmt == 3:
        words = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
    elif fmt == 4:
        words = ((r >> 4) << 12) | ((g >> 4) << 8) | ((b >> 4) << 4) | (a >> 4)
    else:
        raise ValueError(f"Unsupported PICA format {fmt}")
    return words.astype('<u2').tobytes()


def _resize(pixels, width, height):
    # Bilinear sampling at texel centers. Leave Blender's image datablock intact.
    if pixels.shape[:2] == (height, width):
        return pixels
    for axis, n in enumerate((width, height)):
        dim = 1 - axis
        old = pixels.shape[dim]
        if old == n:
            continue
        at = np.clip((np.arange(n) + 0.5) * old / n - 0.5, 0, old - 1)
        lo = at.astype(np.int32)
        frac = (at - lo).astype(np.float32).reshape((1, n, 1) if dim else (n, 1, 1))
        pixels = pixels.take(lo, axis=dim) * (1 - frac) + pixels.take(np.minimum(lo + 1, old - 1), axis=dim) * frac
    return pixels


def rgba8(pixels, color=True):
    if not np.isfinite(pixels).all():
        raise ValueError("Image contains non-finite pixel values")
    pixels = np.clip(pixels, 0, 1)
    if color:
        rgb = pixels[..., :3]
        rgb[:] = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)
    return np.rint(pixels * 255).astype(np.uint8)


def image_pixels(image):
    w, h = image.size
    if not w or not h or len(image.pixels) != w * h * 4:
        raise ValueError(f"Cannot read '{image.name}'. Load or pack an RGBA image first")
    pixels = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(h, w, 4)[::-1]
    if image.alpha_mode == 'PREMUL':
        a = pixels[..., 3:4]
        np.divide(pixels[..., :3], a, where=a > 0, out=pixels[..., :3])
    if image.alpha_mode == 'NONE':
        pixels[..., 3] = 1
    # Blender's byte-backed sRGB pixels are already encoded. Float buffers
    # and explicitly linear byte images need an output transfer function.
    space = image.colorspace_settings
    return pixels, not space.is_data and (image.is_float or space.name.lower().startswith("linear"))


def from_image(name, image, fallback, fmt, resize, warnings):
    if image is None:
        pixels = np.broadcast_to(np.array(fallback, dtype=np.float32), (8, 8, 4))
        color = True
    else:
        pixels, color = image_pixels(image)
    h, w = pixels.shape[:2]

    def fit(n):
        return min(1024, max(8, 1 << (n - 1).bit_length()))

    if (w, h) != (fit(w), fit(h)):
        if not resize:
            raise ValueError(f"'{name}' is {w}×{h}. Use powers of two from 8 to 1024 or enable Resize")
        w, h = fit(w), fit(h)
        warnings.add(f"Resized '{name}' to {w}×{h}")
        pixels = _resize(pixels, w, h)
    rgba = rgba8(pixels, color)
    if fmt in (1, 3, 12) and np.any(rgba[..., 3] != 255):
        warnings.add(f"'{name}' loses alpha in an RGB format")
    return Texture(name, w, h, fmt, encode_pixels(rgba, fmt))
