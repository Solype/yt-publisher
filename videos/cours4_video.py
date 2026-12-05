#!/usr/bin/env python3
"""Les vidéos d'explication du cours 4 de calcul quantique (portes, intrication, mesure, espérance, écart-type).

Même principe que compiler_video.py (scènes dessinées image par image, découpées en « beats » de narration),
mais la voix vient de Gemini TTS (comme gemini.py) et le dessin n'utilise que pycairo : ça tourne aussi sous Windows.
"""
import argparse
import base64
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave

import cairo
import numpy as np

from env import env

FPS = 30
RATE = 48000
LEAD, GAP, TAIL = 0.5, 0.4, 0.9  # silences : début de scène, entre deux beats, fin de scène
W, H = 1920, 1080
BG, SURF, LINE = "0f1719", "152125", "26373b"
FG, MUTED, TEAL, ORANGE = "e2ebe8", "95a7a8", "6cc2ad", "e48b60"
TEAL_BG, ORANGE_BG = "1b3530", "3a2319"
SANS, MATH = "Segoe UI", "Cambria Math"
MATHCH = set("|⟨⟩ψαβθ√⊗⊕πΔ₀₁₂²·−Σ†ℏω∝∫⟹")
VOICE, MODEL = "Sadachbia", "gemini-3.8-flash-tts"
STYLE = ("un professeur de mathématiques français, calme, clair et chaleureux, qui explique à un étudiant ; "
         "rythme posé, articulation nette, intonation naturelle")


def ease(t, start, dur=0.5):
    x = min(1.0, max(0.0, (t - start) / dur))
    return x * x * (3 - 2 * x)


def mix(a, b, k):
    return a + (b - a) * k


# ---------------------------------------------------------------- dessin

class Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
        self.cr = cairo.Context(self.surface)

    def color(self, rgb, alpha=1.0):
        self.cr.set_source_rgba(*(int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4)), alpha)

    def clear(self):
        self.color(BG)
        self.cr.paint()

    def font(self, size, bold=False, math_=None, s=""):
        m = math_ if math_ is not None else any(c in MATHCH for c in s)
        self.cr.select_font_face(MATH if m else SANS, cairo.FONT_SLANT_NORMAL,
                                 cairo.FONT_WEIGHT_BOLD if bold and not m else cairo.FONT_WEIGHT_NORMAL)
        self.cr.set_font_size(size * (1.08 if m else 1))

    def measure(self, s, size, bold=False, math_=None):
        self.font(size, bold, math_, s)
        return self.cr.text_extents(s).x_advance

    def text(self, x, y, s, size, color=FG, alpha=1.0, bold=False, anchor=0.5, math_=None):
        """y = milieu de la ligne ; anchor 0 = gauche, 0.5 = centre, 1 = droite."""
        if alpha <= 0 or not s:
            return
        self.font(size, bold, math_, s)
        ref = self.cr.text_extents("Hx")
        w = self.cr.text_extents(s).x_advance
        self.color(color, alpha)
        self.cr.move_to(x - w * anchor, y - (ref.y_bearing + ref.height / 2))
        self.cr.show_text(s)
        self.cr.new_path()  # sinon le prochain tracé part de la fin du texte

    def runs(self, x, y, parts, size, alpha=1.0, anchor=0.5, math_=True):
        """Une ligne en plusieurs couleurs : parts = [(texte, couleur)]."""
        widths = [self.measure(s, size, math_=math_) for s, _ in parts]
        x -= sum(widths) * anchor
        for (s, c), w in zip(parts, widths):
            self.text(x, y, s, size, c, alpha, anchor=0, math_=math_)
            x += w

    def box(self, x, y, w, h, fill=SURF, stroke=LINE, alpha=1.0, r=16, lw=2):
        if alpha <= 0:
            return
        cr = self.cr
        r = min(r, w / 2, h / 2)
        cr.new_sub_path()
        for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
            cr.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
        cr.close_path()
        if fill:
            self.color(fill, alpha)
            cr.fill_preserve()
        if stroke:
            self.color(stroke, alpha)
            cr.set_line_width(lw)
            cr.stroke_preserve()
        cr.new_path()

    def pill(self, x, y, s, size, fg=TEAL, bg=TEAL_BG, alpha=1.0, pad=24):
        w = self.measure(s, size) + 2 * pad
        h = size * 1.8
        self.box(x - w / 2, y - h / 2, w, h, bg, fg, alpha)
        self.text(x, y, s, size, fg, alpha)
        return w

    def line(self, x1, y1, x2, y2, color=LINE, alpha=1.0, lw=3, dash=None):
        if alpha <= 0:
            return
        cr = self.cr
        self.color(color, alpha)
        cr.set_line_width(lw)
        cr.set_dash(dash or [])
        cr.move_to(x1, y1)
        cr.line_to(x2, y2)
        cr.stroke()
        cr.set_dash([])

    def arrow(self, x1, y1, x2, y2, k=1.0, color=MUTED, alpha=1.0, lw=4, head=22):
        if k <= 0 or alpha <= 0:
            return
        ex, ey = mix(x1, x2, k), mix(y1, y2, k)
        self.line(x1, y1, ex, ey, color, alpha, lw)
        if head and k > 0.95 and math.hypot(ex - x1, ey - y1) > head:
            a = math.atan2(y2 - y1, x2 - x1)
            cr = self.cr
            cr.move_to(ex, ey)
            for d in (2.65, -2.65):
                cr.line_to(ex + head * math.cos(a + d), ey + head * math.sin(a + d))
            cr.close_path()
            self.color(color, alpha)
            cr.fill()

    def circle(self, x, y, r, fill=None, stroke=None, alpha=1.0, lw=3):
        if alpha <= 0:
            return
        cr = self.cr
        cr.arc(x, y, r, 0, 2 * math.pi)
        if fill:
            self.color(fill, alpha)
            cr.fill_preserve()
        if stroke:
            self.color(stroke, alpha)
            cr.set_line_width(lw)
            cr.stroke_preserve()
        cr.new_path()

    def matrix(self, x, y, rows, size=46, alpha=1.0, colors=None, cell=None):
        """Matrice centrée en (x, y). colors[(i, j)] = couleur d'une case."""
        n, m = len(rows), len(rows[0])
        cw = cell or max(self.measure(str(v), size, math_=True) for r in rows for v in r) + size * 0.9
        ch = size * 1.45
        w, h = m * cw, n * ch
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                self.text(x - w / 2 + (j + 0.5) * cw, y - h / 2 + (i + 0.5) * ch, str(v), size,
                          (colors or {}).get((i, j), FG), alpha, math_=True)
        for side in (-1, 1):
            bx = x + side * (w / 2 + 6)
            self.line(bx, y - h / 2, bx, y + h / 2, FG, alpha, 3)
            self.line(bx, y - h / 2, bx - side * 14, y - h / 2, FG, alpha, 3)
            self.line(bx, y + h / 2, bx - side * 14, y + h / 2, FG, alpha, 3)
        return w


def title_bar(g, s, alpha=1.0):
    g.text(960, 80, s, 40, MUTED, alpha, bold=True)


# ---------------------------------------------------------------- sphère de Bloch

def rotate(v, axis, ang):
    k = np.array(axis, float)
    k /= np.linalg.norm(k)
    v = np.array(v, float)
    return v * math.cos(ang) + np.cross(k, v) * math.sin(ang) + k * np.dot(k, v) * (1 - math.cos(ang))


def proj(p, az=math.radians(32), el=math.radians(18)):
    x, y, z = p
    u = -x * math.sin(az) + y * math.cos(az)
    v = x * math.cos(az) + y * math.sin(az)
    return u, z * math.cos(el) - v * math.sin(el), v * math.cos(el) + z * math.sin(el)


def bloch(g, cx, cy, R, vec=None, alpha=1.0, axis=None, axis_label=None, trail=None, color=ORANGE, plus_minus=True):
    def P(p):
        u, s, _ = proj(p)
        return cx + R * u, cy - R * s

    g.circle(cx, cy, R, SURF, LINE, alpha * 0.9, 3)
    for ring in ([(math.cos(a), math.sin(a), 0) for a in np.linspace(0, 2 * math.pi, 120)],
                 [(math.cos(a), 0, math.sin(a)) for a in np.linspace(0, 2 * math.pi, 120)]):
        for a, b in zip(ring, ring[1:]):
            front = proj(a)[2] > 0
            x1, y1 = P(a)
            x2, y2 = P(b)
            g.line(x1, y1, x2, y2, LINE if front else "1d2b2e", alpha, 2)
    for p, q in (((0, 0, -1), (0, 0, 1)), ((-1, 0, 0), (1, 0, 0)), ((0, -1, 0), (0, 1, 0))):
        g.line(*P(p), *P(q), "33474b", alpha, 2, [8, 8])
    labels = [((0, 0, 1.2), "|0⟩"), ((0, 0, -1.2), "|1⟩"), ((1.32, 0, 0), "|+⟩"), ((0, 1.3, 0), "|+i⟩")]
    if plus_minus:
        labels.append(((-1.3, 0, 0), "|−⟩"))
    for p, s in labels:
        g.text(*P(p), s, 40, MUTED, alpha)
    if axis is not None:
        a = np.array(axis, float) / np.linalg.norm(axis)
        g.line(*P(-1.25 * a), *P(1.25 * a), TEAL, alpha, 4, [14, 10])
        if axis_label:
            g.text(*P(1.42 * a), axis_label, 36, TEAL, alpha, bold=True)
    if trail is not None and len(trail) > 1:
        for a, b in zip(trail, trail[1:]):
            g.line(*P(a), *P(b), color, alpha * 0.45, 4)
    if vec is not None:
        x, y = P(vec)
        g.arrow(cx, cy, x, y, 1, color, alpha, 7, 28)
        g.circle(x, y, 9, color, None, alpha)
        g.circle(cx, cy, 6, FG, None, alpha)


def turn(v, axis, ang, k, steps=40):
    """Le vecteur tourné de k * ang, et la trace parcourue."""
    trail = [rotate(v, axis, ang * k * i / steps) for i in range(steps + 1)]
    return trail[-1], trail


# ---------------------------------------------------------------- circuits

def wire(g, x1, x2, y, label=None, alpha=1.0):
    g.line(x1, y, x2, y, MUTED, alpha, 3)
    if label:
        g.text(x1 - 20, y, label, 38, MUTED, alpha, anchor=1)


def gate(g, x, y, s, alpha=1.0, hot=False, size=46):
    g.box(x - 42, y - 42, 84, 84, ORANGE_BG if hot else TEAL_BG, ORANGE if hot else TEAL, alpha, 10, 3)
    g.text(x, y, s, size, ORANGE if hot else TEAL, alpha, bold=True)


def cnot(g, x, yc, yt, alpha=1.0, hot=False):
    c = ORANGE if hot else TEAL
    g.line(x, yc, x, yt + (26 if yt > yc else -26), c, alpha, 4)
    g.circle(x, yc, 13, c, None, alpha)
    g.circle(x, yt, 26, BG, c, alpha, 4)
    g.line(x - 26, yt, x + 26, yt, c, alpha, 4)
    g.line(x, yt - 26, x, yt + 26, c, alpha, 4)


def cz(g, x, y1, y2, alpha=1.0, hot=False):
    c = ORANGE if hot else TEAL
    g.line(x, y1, x, y2, c, alpha, 4)
    g.circle(x, y1, 13, c, None, alpha)
    g.circle(x, y2, 13, c, None, alpha)


# ---------------------------------------------------------------- scènes communes

def make_title(num, title, sub):
    def s(g, t, b):
        g.text(960, 380, f"Cours 4 · vidéo {num}/{len(VIDEOS)}", 40, TEAL, ease(t, 0), bold=True)
        g.text(960, 500, title, 92, FG, ease(t, 0.2), bold=True)
        g.text(960, 620, sub, 44, MUTED, ease(t, 0.5))
    return s


# ---------------------------------------------------------------- vidéo 1 : portes = rotations

def v1_sphere(g, t, b):
    title_bar(g, "Un qubit = une flèche · une porte = une rotation")
    ang = math.radians(130) * (ease(t, b[1] + 1.0, 1.6) - ease(t, b[1] + 4.2, 1.6))
    v, tr = turn((0, 0, 1), (1, 1, 0.3), ang, 1)
    bloch(g, 760, 580, 330, v, ease(t, 0), axis=(1, 1, 0.3) if t > b[1] else None, trail=tr if t > b[1] else None)
    a = ease(t, b[1])
    g.text(1300, 430, "U unitaire :", 46, FG, a, bold=True, anchor=0)
    g.text(1300, 520, "UU† = U†U = I", 50, TEAL, a, anchor=0)
    g.text(1300, 620, "• longueur conservée", 40, FG, ease(t, b[1] + 1.4), anchor=0)
    g.text(1300, 690, "• réversible : U⁻¹ = U†", 40, FG, ease(t, b[1] + 4.2), anchor=0, math_=True)


def v1_x(g, t, b):
    title_bar(g, "Porte X : demi-tour autour de l'axe x")
    v, tr = turn((0, 0, 1), (1, 0, 0), math.pi, ease(t, b[0] + 1.6, 2.2))
    bloch(g, 700, 580, 330, v, axis=(1, 0, 0), axis_label="x", trail=tr)
    g.matrix(1350, 420, [["0", "1"], ["1", "0"]], 56)
    g.text(1180, 420, "X =", 56, FG, anchor=1, math_=True)
    g.text(1350, 620, "X|0⟩ = |1⟩", 60, ORANGE, ease(t, b[0] + 3.6))
    g.text(1350, 720, "le « NON » quantique", 42, MUTED, ease(t, b[0] + 4.2))


def v1_z(g, t, b):
    title_bar(g, "Porte Z : demi-tour autour de l'axe z")
    if t < b[1]:
        k = ease(t, b[0] + 1.5, 2.0)
        ring = [(0.35 * math.cos(a), 0.35 * math.sin(a), 0.94) for a in np.linspace(0, math.pi * k, 30)]
        bloch(g, 700, 580, 330, (0, 0, 1), axis=(0, 0, 1), axis_label="z", trail=ring if k > 0 else None, color=ORANGE)
        g.text(1350, 600, "Z|0⟩ = |0⟩", 60, TEAL, ease(t, b[0] + 2.5))
        g.text(1350, 700, "rien ne bouge", 42, MUTED, ease(t, b[0] + 3))
    else:
        v, tr = turn((1, 0, 0), (0, 0, 1), math.pi, ease(t, b[1] + 1.8, 2.2))
        bloch(g, 700, 580, 330, v, axis=(0, 0, 1), axis_label="z", trail=tr)
        g.text(1350, 600, "Z|+⟩ = |−⟩", 60, ORANGE, ease(t, b[1] + 4.0))
        g.text(1350, 700, "changement de phase", 42, MUTED, ease(t, b[1] + 4.5))
    g.matrix(1350, 400, [["1", "0"], ["0", "−1"]], 56)
    g.text(1170, 400, "Z =", 56, FG, anchor=1, math_=True)


def v1_rot(g, t, b):
    title_bar(g, "Rotations R_X, R_Y, R_Z : un angle θ quelconque")
    th = math.radians(60) * ease(t, b[0] + 1.5, 2.5)
    v, tr = turn((0, 0, 1), (0, 1, 0), th, 1)
    bloch(g, 640, 600, 320, v, axis=(0, 1, 0), axis_label="y", trail=tr)
    g.text(1080, 330, "R_Y(θ) =", 50, FG, anchor=0, math_=True)
    g.matrix(1530, 330, [["cos θ/2", "−sin θ/2"], ["sin θ/2", "cos θ/2"]], 44,
             colors={(i, j): ORANGE for i in range(2) for j in range(2)} if t > b[1] else None)
    g.text(1080, 520, f"θ = {math.degrees(th):.0f}° sur la sphère", 46, TEAL, ease(t, b[0] + 1.2), anchor=0, math_=True)
    a = ease(t, b[1] + 0.5)
    g.text(1080, 620, f"θ/2 = {math.degrees(th) / 2:.0f}° dans les amplitudes", 46, ORANGE, a, anchor=0, math_=True)
    g.text(1080, 740, f"R_Y(θ)|0⟩ = {math.cos(th / 2):.2f}|0⟩ + {math.sin(th / 2):.2f}|1⟩".replace(".", ","), 44, FG,
           ease(t, b[1] + 2.5), anchor=0)


def v1_h(g, t, b):
    title_bar(g, "Hadamard : demi-tour autour de l'axe (x + z)")
    axis = (1, 0, 1)
    v, tr = turn((0, 0, 1), axis, math.pi, ease(t, b[0] + 2.4, 2.4))
    bloch(g, 700, 580, 330, v, axis=axis, axis_label="x+z", trail=tr)
    g.text(1120, 400, "H =", 56, FG, anchor=1, math_=True)
    g.text(1180, 400, "1/√2", 44, FG, anchor=0, math_=True)
    g.matrix(1420, 400, [["1", "1"], ["1", "−1"]], 52)
    a = ease(t, b[1])
    g.text(1460, 600, "H|0⟩ = |+⟩ = (|0⟩ + |1⟩)/√2", 50, ORANGE, a)
    g.text(1460, 700, "la superposition égale", 42, MUTED, ease(t, b[1] + 0.6))


V1 = [
    (make_title(1, "Les portes = des rotations", "Pauli, rotations, Hadamard sur la sphère de Bloch"),
     [("Les portes quantiques, vues comme des rotations.", "Les portes quantiques, vues comme des rotations.")]),
    (v1_sphere, ["Un qubit, c'est une flèche sur la sphère de Bloch : |0⟩ en haut, |1⟩ en bas.",
                 "Une porte est une matrice unitaire : elle fait tourner la flèche sans changer sa longueur, "
                 "et on peut toujours revenir en arrière."]),
    (v1_x, ["La porte X fait un demi-tour autour de l'axe x : |0⟩ devient |1⟩. C'est le « non » quantique."]),
    (v1_z, ["La porte Z fait un demi-tour autour de l'axe z. Sur |0⟩, rien ne bouge.",
            "Mais |+⟩ devient |−⟩ : Z change la phase, pas les probabilités."]),
    (v1_rot, ["Les portes de rotation tournent d'un angle θ quelconque autour d'un axe.",
              "Piège classique : dans la matrice, on voit θ sur deux. Soixante degrés sur la sphère, "
              "c'est trente degrés dans les amplitudes."]),
    (v1_h, ["Enfin, Hadamard fait un demi-tour autour de l'axe à mi-chemin entre x et z.",
            "Résultat : |0⟩ devient |+⟩, la superposition égale de |0⟩ et |1⟩."]),
]


# ---------------------------------------------------------------- vidéo 2 : CNOT et intrication

def v2_cnot(g, t, b):
    title_bar(g, "CNOT : NON contrôlé")
    a = ease(t, 0)
    wire(g, 260, 760, 420, "contrôle", a)
    wire(g, 260, 760, 620, "cible", a)
    cnot(g, 510, 420, 620, a)
    rows = [("|00⟩", "|00⟩"), ("|01⟩", "|01⟩"), ("|10⟩", "|11⟩"), ("|11⟩", "|10⟩")]
    for i, (x, y) in enumerate(rows):
        hot = t > b[1] and i >= 2
        al = ease(t, b[0] + 0.8 + i * 0.25)
        yy = 330 + i * 120
        g.box(1050, yy - 48, 600, 96, ORANGE_BG if hot else SURF, ORANGE if hot else LINE, al, 12)
        g.text(1180, yy, x, 54, FG, al)
        g.arrow(1290, yy, 1400, yy, al, MUTED, al)
        g.text(1520, yy, y, 54, ORANGE if hot else FG, al)
    g.text(1350, 840, "|c, t⟩ ⟶ |c, c ⊕ t⟩", 50, TEAL, ease(t, b[1] + 1.5))
    g.text(960, 960, "sur des états de base : une simple permutation", 42, MUTED, ease(t, b[2]))


GHZ = [["|000⟩"],
       ["(", "|000⟩", " + ", "|1", "00⟩", ")/√2"],
       ["(", "|000⟩", " + ", "|11", "0⟩", ")/√2"],
       ["(", "|000⟩", " + ", "|111⟩", ")/√2"]]


def v2_ghz(g, t, b):
    title_bar(g, "Préparer un état intriqué à 3 qubits")
    ys = [300, 420, 540]
    for i, y in enumerate(ys):
        wire(g, 380, 1540, y, f"q{'₀₁₂'[i]}")
    stage = sum(t >= x for x in b[1:4])
    gate(g, 640, ys[0], "H", hot=stage == 1)
    cnot(g, 960, ys[0], ys[1], hot=stage == 2)
    cnot(g, 1280, ys[1], ys[2], hot=stage == 3)
    if stage:
        x = [640, 960, 1280][stage - 1] + 100
        g.line(x, 240, x, 600, ORANGE, 0.6, 3, [10, 8])
    parts = GHZ[stage]
    hot = {1: 3, 2: 3, 3: 3}.get(stage)
    cols = []
    for i, s in enumerate(parts):
        cols.append((s, ORANGE if i == hot else FG))
    k = ease(t, ([0] + b[1:4])[stage] + 0.3)
    g.runs(960, 760, cols, 72, k)
    g.text(960, 880, "terme par terme : le CNOT n'agit que là où le contrôle vaut 1", 40, MUTED,
           ease(t, b[2]) * (1 - ease(t, b[4])))
    g.text(960, 880, "état GHZ : on mesure 000 ou 111, jamais un mélange", 44, TEAL, ease(t, b[4]), bold=True)
    g.text(960, 1000, "convention du cours : q₀ est le chiffre de gauche", 30, MUTED, ease(t, 0))


def v2_cz(g, t, b):
    title_bar(g, "CZ : un signe moins sur |11⟩")
    g.text(330, 500, "CZ =", 56, FG, anchor=1, math_=True)
    rows = [["1", "0", "0", "0"], ["0", "1", "0", "0"], ["0", "0", "1", "0"], ["0", "0", "0", "−1"]]
    g.matrix(620, 500, rows, 50, colors={(3, 3): ORANGE} if t > b[0] + 1.5 else None)
    for i, s in enumerate(["|00⟩", "|01⟩", "|10⟩", "|11⟩"]):
        g.text(900, 500 + (i - 1.5) * 72.5, s, 38, ORANGE if i == 3 and t > b[0] + 1.5 else MUTED, anchor=0)
    a = ease(t, b[1])
    for x in (1130, 1440, 1750):
        wire(g, x - 110, x + 110, 420, alpha=a)
        wire(g, x - 110, x + 110, 580, alpha=a)
    for x, dot, box in ((1130, 420, 580), (1440, 580, 420)):  # Z contrôlé par le haut, puis par le bas
        g.line(x, dot, x, box, TEAL, a, 4)
        g.circle(x, dot, 13, TEAL, None, a)
        gate(g, x, box, "Z", a, size=40)
    g.text(1285, 500, "=", 56, FG, a)
    g.text(1595, 500, "=", 56, FG, a)
    cz(g, 1750, 420, 580, a, hot=True)
    g.text(1440, 720, "contrôle et cible : même rôle", 44, TEAL, ease(t, b[1] + 0.8))


def v2_equiv(g, t, b):
    title_bar(g, "Un CNOT fabriqué avec un CZ")
    a = ease(t, 0)
    for y in (420, 580):
        wire(g, 220, 900, y, alpha=a)
        wire(g, 1240, 1640, y, alpha=a)
    gate(g, 380, 580, "H", a, hot=t > b[0] + 1)
    cz(g, 560, 420, 580, a, hot=t > b[0] + 1)
    gate(g, 740, 580, "H", a, hot=t > b[0] + 1)
    g.text(1070, 500, "=", 70, FG, a)
    cnot(g, 1440, 420, 580, a)
    g.text(960, 760, "c'est HZH = X, appliqué seulement quand le contrôle vaut 1", 44, TEAL, ease(t, b[0] + 2))
    g.text(960, 860, "atomes neutres (Pasqal) : le CZ est natif, le CNOT est compilé ainsi", 40, MUTED, ease(t, b[1]))


def v2_swap(g, t, b):
    title_bar(g, "SWAP = 3 CNOT")
    for y in (420, 580):
        wire(g, 220, 520, y)
        wire(g, 860, 1700, y)
    g.line(370, 420, 370, 580, TEAL, 1, 4)
    for y in (420, 580):
        g.line(352, y - 18, 388, y + 18, TEAL, 1, 5)
        g.line(352, y + 18, 388, y - 18, TEAL, 1, 5)
    g.text(690, 500, "=", 70, FG)
    for i, x in enumerate((1040, 1280, 1520)):
        cnot(g, x, 420 if i != 1 else 580, 580 if i != 1 else 420, ease(t, b[0] + 1.6 + i * 0.6))
    g.text(960, 760, "|a, b⟩ ⟶ |b, a⟩", 56, TEAL, ease(t, b[0] + 0.8))
    g.text(960, 880, "rapprocher deux qubits éloignés sur une puce coûte cher en bruit", 40, MUTED, ease(t, b[0] + 4))


V2 = [
    (make_title(2, "CNOT et intrication", "contrôle, cible, et l'état GHZ"),
     ["Deuxième vidéo : le CNOT, et comment il fabrique de l'intrication."]),
    (v2_cnot, ["Le CNOT agit sur deux qubits : un contrôle et une cible.",
               "Si le contrôle vaut 1, la cible est inversée. Sinon, rien ne se passe.",
               "Sur des états de base, il ne fait que permuter. Tout change quand le contrôle est en superposition."]),
    (v2_ghz, [("On part de |000⟩.", "Préparons un état intriqué à trois qubits. On part de zéro, zéro, zéro."),
              ("H sur q₀ : deux termes, |000⟩ et |100⟩.",
               "Hadamard sur le premier qubit crée deux termes : zéro zéro zéro, et un zéro zéro."),
              ("1er CNOT : dans |100⟩, le contrôle vaut 1, q₁ bascule.",
               "Premier CNOT : dans le terme un zéro zéro, le contrôle vaut un, donc le deuxième qubit bascule."),
              ("2e CNOT : q₂ bascule à son tour.", "Deuxième CNOT : le troisième qubit bascule à son tour."),
              ("État GHZ : 000 ou 111, jamais un mélange.",
               "C'est l'état G H Z : à la mesure, on obtient zéro zéro zéro ou un un un, jamais un mélange.")]),
    (v2_cz, [("CZ met un signe moins sur |11⟩, et seulement sur lui.",
              "La porte C Z met un signe moins sur un un, et seulement sur lui."),
             ("Contrôle et cible jouent le même rôle : deux points.",
              "Contrôle et cible jouent donc le même rôle : on la dessine avec deux points.")]),
    (v2_equiv, [("Hadamard avant et après sur la cible : le CZ devient un CNOT.",
                 "Avec une Hadamard sur la cible avant et après, un C Z devient un CNOT."),
                ("Les machines à atomes neutres font des CZ : les CNOT sont compilés ainsi.",
                 "Les machines à atomes neutres font naturellement des C Z : le compilateur fabrique les CNOT comme ça.")]),
    (v2_swap, ["Dernière porte : SWAP échange deux qubits. Elle coûte trois CNOT, donc du bruit, "
               "chaque fois qu'il faut rapprocher deux qubits éloignés sur une puce."]),
]


# ---------------------------------------------------------------- vidéo 3 : la mesure

RNG = np.random.RandomState(7)
SHOTS = (RNG.random_sample(800) > 2 / 3).astype(int)  # 0 avec probabilité 2/3


def v3_shots(g, t, b):
    title_bar(g, "Mesurer = tirer un bit au hasard")
    g.text(960, 190, "|ψ⟩ = √(2/3)|0⟩ + √(1/3)|1⟩", 56, FG, ease(t, 0))
    if t < b[1]:
        k = ease(t, b[0] + 1.2)
        g.box(760, 330, 400, 150, SURF, TEAL, ease(t, 0.3))
        g.text(960, 405, "mesure", 50, TEAL, ease(t, 0.3), bold=True)
        g.arrow(960, 490, 960, 600, k, ORANGE)
        g.text(960, 680, "0", 110, ORANGE, ease(t, b[0] + 2), bold=True)
        g.text(960, 820, "un seul bit · la superposition est détruite", 44, MUTED, ease(t, b[0] + 2.6))
        return
    n = 0 if t < b[1] + 1 else min(len(SHOTS), int(((t - b[1] - 1) / 7.0) ** 2 * len(SHOTS)) + 1)
    seen = SHOTS[:n]
    # les derniers bits tirés
    for i, bit in enumerate(seen[-24:]):
        x = 240 + i * 60
        g.box(x - 25, 290, 50, 64, ORANGE_BG if bit else TEAL_BG, ORANGE if bit else TEAL, 1, 8)
        g.text(x, 322, str(bit), 38, ORANGE if bit else TEAL, bold=True)
    g.text(960, 420, f"N = {n} mesures", 46, FG)
    base, hmax = 920, 380
    for j, (lab, c, p) in enumerate((("0", TEAL, 2 / 3), ("1", ORANGE, 1 / 3))):
        x = 760 + j * 400
        f = (seen == j).mean() if n else 0
        g.box(x - 90, base - hmax * f, 180, max(hmax * f, 2), c, None, 0.85, 6)
        g.line(x - 130, base - hmax * p, x + 130, base - hmax * p, FG, ease(t, b[2]), 3, [10, 8])
        g.text(x, base + 40, f"#{lab}/N = {f:.2f}".replace(".", ","), 40, c)
        g.text(x + 170, base - hmax * p, ["2/3", "1/3"][j], 40, FG, ease(t, b[2]), anchor=0)
    g.text(1620, 660, "p(0) = |α|²", 46, TEAL, ease(t, b[2] + 1), anchor=0.5)
    g.text(1620, 740, "p(1) = |β|²", 46, ORANGE, ease(t, b[2] + 1.5), anchor=0.5)


def v3_proj(g, t, b):
    title_bar(g, "Projecteur : garder la composante sur |0⟩")
    ox, oy, L = 420, 820, 560
    a0 = ease(t, 0)
    g.arrow(ox, oy, ox + L + 120, oy, 1, MUTED, a0, 3)
    g.arrow(ox, oy, ox, oy - L - 120, 1, MUTED, a0, 3)
    g.text(ox + L + 170, oy, "|0⟩", 46, MUTED, a0)
    g.text(ox, oy - L - 160, "|1⟩", 46, MUTED, a0)
    al, be = math.sqrt(2 / 3), math.sqrt(1 / 3)
    px, py = ox + L * al, oy - L * be
    g.arrow(ox, oy, px, py, ease(t, 0.4), ORANGE, 1, 6)
    g.text(px + 40, py - 30, "|ψ⟩", 50, ORANGE, ease(t, 0.6), anchor=0)
    k = ease(t, b[1])
    g.line(px, py, px, mix(py, oy, k), FG, k, 3, [10, 8])
    g.line(ox, oy, mix(ox, px, ease(t, b[1] + 0.8)), oy, TEAL, ease(t, b[1] + 0.8), 12)
    g.text((ox + px) / 2, oy + 50, "α", 50, TEAL, ease(t, b[1] + 0.8))
    g.text(1420, 330, "P₀ = |0⟩⟨0|", 56, FG, ease(t, b[0] + 0.5))
    g.matrix(1420, 470, [["1", "0"], ["0", "0"]], 50, ease(t, b[0] + 1))
    g.text(1420, 680, "p(0) = ⟨ψ|P₀|ψ⟩ = |α|²", 52, TEAL, ease(t, b[1] + 1.6))
    g.text(1420, 780, "= 2/3", 60, TEAL, ease(t, b[1] + 3), bold=True)


TERMS = ["|00⟩", "|10⟩", "|11⟩"]


def v3_partial(g, t, b):
    title_bar(g, "Mesurer un seul qubit sur deux")
    g.text(960, 200, "|ψ⟩ = (|00⟩ + |10⟩ + |11⟩)/√3", 56, FG, ease(t, 0))
    gone = ease(t, b[3] + 0.5)
    slide = ease(t, b[3] + 1.4)
    for i, s in enumerate(TERMS):
        x = 960 + (i - 1) * 380
        if i:
            x = mix(x, 960 + (i - 1.5) * 380, slide)
        alpha = 1 - gone if i == 0 else 1
        hot = t > b[2] and i > 0
        cool = t > b[2] and i == 0
        g.box(x - 150, 380, 300, 220, ORANGE_BG if hot else TEAL_BG if cool else SURF,
              ORANGE if hot else TEAL if cool else LINE, alpha * ease(t, 0.4 + i * 0.2))
        first = ease(t, b[1])
        g.runs(x, 460, [("|", FG), (s[1], ORANGE if first else FG), (s[2:], FG)], 70, alpha * ease(t, 0.4 + i * 0.2))
        amp = "1/√3" if t < b[3] + 2.2 or i == 0 else "1/√2"
        g.text(x, 550, amp, 44, TEAL if amp == "1/√2" else MUTED, alpha)
    a = ease(t, b[2]) * (1 - ease(t, b[3]))
    g.text(560, 720, "p(a = 0) = 1/3", 54, TEAL, a, bold=True)
    g.text(1360, 720, "p(a = 1) = 2/3", 54, ORANGE, a, bold=True)
    g.text(960, 720, "résultat a = 1 : on efface |00⟩ et on renormalise", 46, ORANGE, ease(t, b[3]))
    g.text(960, 860, "|ψ'⟩ = (|10⟩ + |11⟩)/√2", 64, TEAL, ease(t, b[3] + 2.6), bold=True)


V3 = [
    (make_title(4, "La mesure", "des bits, des fréquences, des projecteurs"), ["Quatrième vidéo : la mesure."]),
    (v3_shots, ["Mesurer un qubit donne un seul bit, et détruit la superposition.",
                "Alors on prépare le même état, on le mesure, et on recommence, encore et encore.",
                ("Plus N grandit, plus les fréquences approchent |α|² et |β|².",
                 "Plus on fait de mesures, plus les fréquences s'approchent des probabilités : "
                 "module d'alpha au carré, et module de bêta au carré.")]),
    (v3_proj, ["Pour calculer une probabilité, on utilise un projecteur.",
               "Le projecteur sur |0⟩ garde la composante sur |0⟩ et efface le reste. La probabilité, c'est la "
               "longueur au carré de ce qui reste : ici, deux tiers."]),
    (v3_partial, [("Deux qubits, trois termes de même poids.", "Deux qubits, trois termes de même poids."),
                  ("On ne mesure que le premier qubit.", "On ne mesure que le premier qubit."),
                  ("Il vaut 0 dans un terme : 1/3. Il vaut 1 dans deux termes : 2/3.",
                   "Il vaut zéro dans un seul terme : probabilité un tiers. Il vaut un dans deux termes : deux tiers."),
                  ("Résultat 1 : |00⟩ disparaît, on renormalise.",
                   "Si on obtient un, le terme zéro zéro disparaît, et on renormalise : il reste un zéro plus un un, "
                   "sur racine de deux.")]),
]


# ---------------------------------------------------------------- vidéo 4 : espérance

def v4_die(g, t, b):
    title_bar(g, "Espérance = moyenne pondérée par les probabilités")
    for k in range(6):
        x = 960 + (k - 2.5) * 220
        a = ease(t, 0.3 + k * 0.15)
        g.box(x - 75, 270, 150, 150, SURF, LINE, a, 20)
        g.text(x, 345, str(k + 1), 76, FG, a, bold=True)
        g.text(x, 470, "1/6", 40, MUTED, a)
    a = ease(t, b[1])
    g.line(400, 700, 1520, 700, MUTED, a, 3)
    for k in range(6):
        x = 400 + k * 224
        g.line(x, 685, x, 715, MUTED, a, 3)
        g.text(x, 750, str(k + 1), 40, MUTED, a)
    x = 400 + 2.5 * 224
    g.arrow(x, 600, x, 680, ease(t, b[1] + 0.6), ORANGE, 1, 5)
    g.text(x, 560, "𝔼 = 3,5", 60, ORANGE, ease(t, b[1] + 0.6), bold=True, math_=True)
    g.text(960, 880, "…mais on ne tire jamais 3,5", 46, TEAL, ease(t, b[1] + 3))


ZS = np.where(np.random.RandomState(11).random_sample(400) < 2 / 3, 1, -1)


def v4_z(g, t, b):
    title_bar(g, "⟨Z⟩ pour |ψ⟩ = √(2/3)|0⟩ + √(1/3)|1⟩")
    n = 0 if t < b[0] + 1.5 else min(len(ZS), int(((t - b[0] - 1.5) / 9.0) ** 1.6 * len(ZS)) + 1)
    s = ZS[:n]
    for i, z in enumerate(s[-20:]):
        x = 260 + i * 72
        g.box(x - 30, 200, 60, 70, TEAL_BG if z > 0 else ORANGE_BG, TEAL if z > 0 else ORANGE, 1, 8)
        g.text(x, 235, "+1" if z > 0 else "−1", 30, TEAL if z > 0 else ORANGE, bold=True, math_=True)
    x0, x1, y0, sc = 260, 1660, 640, 260  # graphe : moyenne courante
    g.line(x0, y0, x1, y0, LINE, 1, 2)
    for v, lab in ((1, "+1"), (-1, "−1"), (1 / 3, "1/3")):
        g.line(x0, y0 - sc * v, x1, y0 - sc * v, TEAL if lab == "1/3" else LINE, ease(t, b[1]) if lab == "1/3" else 1,
               2, [10, 8])
        g.text(x0 - 20, y0 - sc * v, lab, 36, TEAL if lab == "1/3" else MUTED, ease(t, b[1]) if lab == "1/3" else 1,
               anchor=1, math_=True)
    if n > 1:
        means = np.cumsum(s) / np.arange(1, n + 1)
        cr = g.cr
        g.color(ORANGE)
        cr.set_line_width(4)
        for i, m in enumerate(means):
            x = x0 + (x1 - x0) * i / (len(ZS) - 1)
            (cr.move_to if i == 0 else cr.line_to)(x, y0 - sc * m)
        cr.stroke()
        g.text(1700, y0 - sc * means[-1], f"{means[-1]:+.2f}".replace(".", ","), 40, ORANGE, anchor=0, math_=True)
    g.text(960, 990, "⟨Z⟩ = (+1)·2/3 + (−1)·1/3 = 1/3", 56, TEAL, ease(t, b[1] + 1.5), bold=True)


def v4_formula(g, t, b):
    title_bar(g, "La formule compacte")
    g.text(960, 380, "𝔼{M} = Σ m · p(m)", 70, FG, ease(t, 0), math_=True)
    g.arrow(960, 470, 960, 560, ease(t, b[0] + 2), ORANGE)
    g.text(960, 660, "⟨M⟩ = ⟨ψ|M|ψ⟩", 96, TEAL, ease(t, b[0] + 2.4), bold=True)
    g.text(960, 820, "pas besoin des probabilités : un calcul direct", 44, MUTED, ease(t, b[0] + 3.5))


def v4_tomo(g, t, b):
    title_bar(g, "Tomographie : les 3 moyennes = les coordonnées de la flèche")
    v = (2 * math.sqrt(2) / 3, 0, 1 / 3)
    bloch(g, 700, 580, 330, v, ease(t, 0))
    cx, cy, R = 700, 580, 330

    def P(p):
        u, s, _ = proj(p)
        return cx + R * u, cy - R * s

    kx, kz = ease(t, b[0] + 1.5), ease(t, b[0] + 3)
    g.line(*P(v), *P((v[0], 0, 0)), TEAL, kx, 3, [8, 8])
    g.circle(*P((v[0], 0, 0)), 9, TEAL, None, kx)
    g.line(*P(v), *P((0, 0, v[2])), TEAL, kz, 3, [8, 8])
    g.circle(*P((0, 0, v[2])), 9, TEAL, None, kz)
    for i, (lab, val, at) in enumerate((("⟨X⟩", "2√2/3 ≈ 0,94", b[0] + 1.5), ("⟨Y⟩", "0", b[0] + 2.3),
                                        ("⟨Z⟩", "1/3 ≈ 0,33", b[0] + 3))):
        g.text(1180, 380 + i * 110, f"{lab} = {val}", 54, TEAL, ease(t, at), anchor=0)
    g.text(1180, 760, "3 séries de mesures, une par axe", 42, MUTED, ease(t, b[1]), anchor=0)


def v4_bell(g, t, b):
    title_bar(g, "⟨X₀Z₁⟩ sur (|00⟩ + |11⟩)/√2")
    cells = [("(+, 0)", "+1"), ("(+, 1)", "−1"), ("(−, 0)", "−1"), ("(−, 1)", "+1")]
    for i, (lab, sgn) in enumerate(cells):
        x = 960 + (i - 1.5) * 360
        pos = sgn == "+1"
        a = ease(t, b[1] + i * 0.3)
        g.box(x - 150, 330, 300, 260, TEAL_BG if pos else ORANGE_BG, TEAL if pos else ORANGE, a)
        g.text(x, 400, lab, 52, FG, a, math_=True)
        g.text(x, 480, "p = 1/4", 40, MUTED, a)
        g.text(x, 545, sgn, 54, TEAL if pos else ORANGE, ease(t, b[1] + 1.6 + i * 0.3), bold=True, math_=True)
    g.text(960, 260, "1er qubit mesuré en X · 2e en Z · résultat = produit des ±1", 40, MUTED, ease(t, b[0] + 0.5))
    g.text(960, 760, "¼ − ¼ − ¼ + ¼ = 0", 72, FG, ease(t, b[2]), math_=True)
    g.text(960, 880, "⟨X₀Z₁⟩ = 0", 64, TEAL, ease(t, b[2] + 1), bold=True)


V4 = [
    (make_title(5, "La valeur moyenne", "espérance, tomographie, mesure jointe"), ["Cinquième vidéo : la valeur moyenne."]),
    (v4_die, ["L'espérance, c'est la moyenne des résultats, pondérés par leur probabilité.",
              "Un dé équilibré donne en moyenne trois virgule cinq. Pourtant, on ne tire jamais trois virgule cinq."]),
    (v4_z, ["En quantique, c'est pareil. Une mesure de Z donne toujours plus un ou moins un.",
            "Avec deux tiers de plus un et un tiers de moins un, la moyenne tend vers un tiers : c'est la valeur "
            "moyenne de Z."]),
    (v4_formula, [("Pas besoin des probabilités : ⟨M⟩ = ⟨ψ|M|ψ⟩.",
                   "Et pas besoin des probabilités : la valeur moyenne se calcule directement. Bra psi, M, ket psi.")]),
    (v4_tomo, ["En mesurant les valeurs moyennes de X, Y et Z, on obtient les trois coordonnées de la flèche.",
               "C'est la tomographie d'état : trois séries de mesures, une par axe."]),
    (v4_bell, ["Dernier exemple : la paire de Bell, mesurée en X sur le premier qubit et en Z sur le second.",
               "Quatre résultats, chacun avec une probabilité d'un quart. Deux comptent plus un, deux comptent moins un.",
               "La valeur moyenne vaut donc zéro."]),
]


# ---------------------------------------------------------------- vidéo 5 : écart-type

def v5_formula(g, t, b):
    title_bar(g, "Écart-type : la dispersion des résultats")
    g.text(960, 420, "ΔM = √(⟨M²⟩ − ⟨M⟩²)", 86, FG, ease(t, 0.3))
    a = ease(t, b[1])
    g.text(960, 600, "Pauli : P² = I  ⟹  ⟨P²⟩ = 1", 56, MUTED, a, math_=True)
    g.text(960, 740, "ΔP = √(1 − ⟨P⟩²)", 80, TEAL, ease(t, b[1] + 1.5), bold=True)


FLIPS = np.where(np.random.RandomState(3).random_sample(16) < 0.5, 1, -1)


def flips(g, t, start, seq, y=300):
    for i, z in enumerate(seq):
        a = ease(t, start + i * 0.35, 0.25)
        x = 1180 + (i % 8) * 80
        yy = y + (i // 8) * 90
        g.box(x - 32, yy - 36, 64, 72, TEAL_BG if z > 0 else ORANGE_BG, TEAL if z > 0 else ORANGE, a, 8)
        g.text(x, yy, "+1" if z > 0 else "−1", 30, TEAL if z > 0 else ORANGE, a, bold=True, math_=True)


def v5_zero(g, t, b):
    title_bar(g, "|0⟩ mesuré en X")
    bloch(g, 620, 600, 320, (0, 0, 1), axis=(1, 0, 0))
    g.text(620, 1050, "axe de mesure : X", 36, TEAL)
    flips(g, t, b[1] + 0.3, FLIPS)
    g.text(1460, 560, "pile ou face", 46, MUTED, ease(t, b[1] + 1), )
    g.text(1460, 680, "⟨X⟩ = 0", 60, FG, ease(t, b[1] + 3))
    g.text(1460, 790, "ΔX = 1", 72, ORANGE, ease(t, b[1] + 4), bold=True)
    g.text(1460, 890, "incertitude maximale", 42, ORANGE, ease(t, b[1] + 4.5))


def v5_plus(g, t, b):
    title_bar(g, "|+⟩ mesuré en X")
    bloch(g, 620, 600, 320, (1, 0, 0), axis=(1, 0, 0))
    g.text(620, 1050, "axe de mesure : X", 36, TEAL)
    flips(g, t, b[1] + 0.3, np.ones(16, int))
    g.text(1460, 560, "état propre de X", 46, MUTED, ease(t, b[0] + 1))
    g.text(1460, 680, "⟨X⟩ = 1", 60, FG, ease(t, b[1] + 3))
    g.text(1460, 790, "ΔX = 0", 72, TEAL, ease(t, b[1] + 4), bold=True)
    g.text(1460, 890, "aucune incertitude", 42, TEAL, ease(t, b[1] + 4.5))


def v5_end(g, t, b):
    title_bar(g, "À retenir")
    g.text(960, 400, "ΔM = 0  ⟺  |ψ⟩ est un état propre de M", 64, TEAL, ease(t, 0.3), math_=True)
    g.text(960, 560, "|0⟩ : certain en Z (ΔZ = 0)", 54, FG, ease(t, b[0] + 2))
    g.text(960, 660, "…totalement incertain en X (ΔX = 1)", 54, ORANGE, ease(t, b[0] + 3.5))


V5 = [
    (make_title(6, "L'écart-type", "l'incertitude d'une mesure"), ["Dernière vidéo : l'écart-type."]),
    (v5_formula, ["L'écart-type mesure à quel point les résultats sont dispersés autour de la moyenne.",
                  "Pour une porte de Pauli, le carré vaut l'identité, et la formule se simplifie."]),
    (v5_zero, [("|0⟩ est au pôle nord, à égale distance de |+⟩ et de |−⟩.",
                "Ket zéro est au pôle nord, à égale distance de ket plus et de ket moins."),
               ("Mesuré en X : pile ou face. Moyenne 0, écart-type 1.",
                "Mesuré en X, c'est pile ou face : moyenne zéro, écart-type un. L'incertitude est maximale.")]),
    (v5_plus, [("|+⟩, lui, est un état propre de X.", "Ket plus, lui, est un état propre de X."),
               ("La mesure donne +1 à tous les coups : écart-type 0.",
                "La mesure donne plus un à tous les coups : écart-type zéro, aucune incertitude.")]),
    (v5_end, ["À retenir : un même état peut être certain pour une mesure, et totalement incertain pour une autre."]),
]

# ---------------------------------------------------------------- vidéo 3 : l'équation de Schrödinger (section 8)

def s8_two(g, t, b):
    title_bar(g, "Le 2e postulat a deux formes")
    a, k = ease(t, b[0]), ease(t, b[1])
    g.box(140, 220, 780, 560, SURF, TEAL, a)
    g.text(530, 290, "par étapes", 44, TEAL, a, bold=True)
    g.pill(300, 470, "|ψ(t₁)⟩", 44, FG, SURF, a, pad=18)
    gate(g, 530, 470, "U", a)
    g.arrow(390, 470, 475, 470, a, MUTED, a)
    g.arrow(585, 470, 665, 470, a, MUTED, a)
    g.pill(760, 470, "|ψ(t₂)⟩", 44, FG, SURF, a, pad=18)
    g.text(530, 650, "|ψ(t₂)⟩ = U|ψ(t₁)⟩", 50, FG, a)
    g.box(1000, 220, 780, 560, SURF, ORANGE, k)
    g.text(1390, 290, "en continu", 44, ORANGE, k, bold=True)
    # une flèche qui avance par petits pas : chaque instant compte
    for i in range(9):
        x = 1100 + i * 70
        g.arrow(x, 470, x + 55, 470 - 30 * math.sin(i / 2), ease(t, b[1] + 0.8 + i * 0.12), ORANGE, k, 3, 12)
    g.text(1390, 650, "iℏ d|ψ⟩/dt = H|ψ⟩", 54, FG, k)
    g.text(960, 900, "la même loi : vue de loin (U) ou instant par instant (Schrödinger)", 42, MUTED, ease(t, b[1] + 3))


def s8_read(g, t, b):
    title_bar(g, "Lire l'équation de Schrödinger")
    parts = [("iℏ", 2), (" d|ψ⟩/dt", 0), ("  =  ", None), ("H", 1), ("|ψ⟩", None)]
    hot = -1 if t >= b[3] else max([i for i, x in enumerate(b[:3]) if t >= x] or [-1])
    order = {0: 0, 1: 1, 2: 2}
    cols = [(s, ORANGE if k is not None and order[k] == hot else FG) for s, k in parts]
    g.runs(960, 330, cols, 110, ease(t, 0))
    notes = [("d|ψ⟩/dt", "la vitesse de l'état : comment la flèche bouge à cet instant"),
             ("H", "le hamiltonien : la matrice de l'énergie du système"),
             ("iℏ", "ℏ : constante de Planck réduite · i : un mouvement qui tourne")]
    for i, (lab, txt) in enumerate(notes):
        a = ease(t, b[i])
        y = 540 + i * 110
        g.box(260, y - 45, 1400, 90, ORANGE_BG if hot == i else SURF, ORANGE if hot == i else LINE, a, 12)
        g.text(330, y, lab, 46, ORANGE if hot == i else TEAL, a, anchor=0)
        g.text(600, y, txt, 38, FG, a, anchor=0)
    g.text(960, 960, "c'est l'énergie qui décide dans quelle direction, et à quelle vitesse, la flèche tourne", 40,
           TEAL, ease(t, b[3]), bold=True)


def s8_car(g, t, b):
    title_bar(g, "Une image : la vitesse et le trajet")
    xs = np.linspace(200, 1720, 200)
    ys = 560 - 120 * np.sin((xs - 200) / 1520 * math.pi * 1.5)
    cr = g.cr
    g.color(LINE)
    cr.set_line_width(10)
    for i, (x, y) in enumerate(zip(xs, ys)):
        (cr.move_to if i == 0 else cr.line_to)(x, y)
    cr.stroke()
    k = min(1.0, max(0.0, (t - b[0] - 0.5) / 5.0))
    i = int(k * (len(xs) - 1))
    cx, cy = xs[i], ys[i]
    g.circle(cx, cy, 22, ORANGE, None, 1)
    if 0 < i < len(xs) - 1:  # la vitesse : une petite flèche tangente
        dx, dy = xs[i + 1] - xs[i - 1], ys[i + 1] - ys[i - 1]
        n = math.hypot(dx, dy)
        g.arrow(cx, cy, cx + 120 * dx / n, cy + 120 * dy / n, 1, ORANGE, ease(t, b[0] + 0.3), 5, 18)
    g.text(200, 690, "départ", 38, MUTED)
    g.text(1720, 360, "arrivée", 38, MUTED)
    g.text(960, 230, "Schrödinger = la vitesse à chaque instant", 46, ORANGE, ease(t, b[0]), bold=True)
    a = ease(t, b[1])
    g.arrow(200, 720, 1720, 420, a, TEAL, a, 5, 26)
    g.text(1100, 700, "U = le trajet complet", 46, TEAL, a, bold=True)
    g.text(960, 900, "additionner les petites vitesses (intégrer) :", 40, FG, ease(t, b[1] + 2))
    g.text(960, 990, "U = e^(−iHt/ℏ)", 64, TEAL, ease(t, b[1] + 3), bold=True)


def s8_energy(g, t, b):
    title_bar(g, "H est hermitien : énergies réelles, évolution unitaire")
    g.text(500, 280, "H = H†", 70, TEAL, ease(t, b[0]), bold=True)
    levels = [(0, "E₀ (fondamental)"), (1.0, "E₁"), (1.6, "E₂"), (2.0, "E₃")]
    for i, (e, lab) in enumerate(levels):
        a = ease(t, b[0] + 1.5 + i * 0.4)
        y = 860 - e * 210
        g.line(260, y, 700, y, ORANGE if i == 0 else FG, a, 5)
        g.text(730, y, lab, 40, ORANGE if i == 0 else FG, a, anchor=0)
    g.arrow(200, 900, 200, 380, ease(t, b[0] + 1.2), MUTED, 1, 3, 18)
    g.text(200, 340, "énergie", 34, MUTED, ease(t, b[0] + 1.2))
    a = ease(t, b[1])
    g.box(1130, 380, 640, 380, SURF, TEAL, a)
    g.text(1450, 460, "H hermitien", 46, FG, a)
    g.arrow(1450, 510, 1450, 580, ease(t, b[1] + 0.8), ORANGE, a)
    g.text(1450, 640, "e^(−iHt/ℏ) unitaire", 50, TEAL, ease(t, b[1] + 1.2), bold=True)
    g.text(1450, 840, "les deux formes du postulat disent la même chose", 36, MUTED, ease(t, b[1] + 3))


def phasor(g, cx, cy, r, mod, ang, color, alpha, label):
    g.circle(cx, cy, r, None, LINE, alpha, 2)
    g.line(cx - r - 20, cy, cx + r + 20, cy, "33474b", alpha, 2)
    g.line(cx, cy - r - 20, cx, cy + r + 20, "33474b", alpha, 2)
    g.arrow(cx, cy, cx + r * mod * math.cos(ang), cy - r * mod * math.sin(ang), 1, color, alpha, 6, 22)
    g.text(cx, cy + r + 60, label, 44, color, alpha)


def s8_diag(g, t, b):
    title_bar(g, "H diagonal : chaque amplitude tourne à sa propre vitesse")
    g.text(330, 300, "H =", 56, FG, ease(t, 0), anchor=1, math_=True)
    g.matrix(520, 300, [["E₀", "0"], ["0", "E₁"]], 52, ease(t, 0))
    run = max(0.0, t - b[1])
    al, be = math.sqrt(2 / 3), math.sqrt(1 / 3)
    a = ease(t, b[1])
    phasor(g, 1060, 330, 150, al, -0.9 * run, TEAL, a, "α · e^(−iE₀t/ℏ)")
    phasor(g, 1560, 330, 150, be, -2.4 * run, ORANGE, a, "β · e^(−iE₁t/ℏ)")
    g.text(1310, 610, "E₁ > E₀ : β tourne plus vite", 38, MUTED, ease(t, b[1] + 2))
    k = ease(t, b[2])
    for i, (p, c, lab) in enumerate(((2 / 3, TEAL, "|α|² = 2/3"), (1 / 3, ORANGE, "|β|² = 1/3"))):
        x = 380 + i * 300
        g.box(x - 70, 960 - 300 * p, 140, 300 * p, c, None, k * 0.85, 6)
        g.text(x, 1000, lab, 38, c, k)
    g.text(1310, 790, "les longueurs ne bougent pas : probabilités constantes", 40, FG, ease(t, b[2] + 0.8))
    g.text(1310, 870, "seule la phase relative tourne", 46, TEAL, ease(t, b[2] + 2), bold=True)


def s8_prec(g, t, b):
    title_bar(g, "H = (ℏω/2)·Z  ⟹  U = R_Z(ωt) : la précession")
    th = math.radians(60)
    start = (math.sin(th), 0, math.cos(th))
    run = max(0.0, t - b[0] - 1.0)
    v = rotate(start, (0, 0, 1), 0.9 * run)
    trail = [rotate(start, (0, 0, 1), 0.9 * s) for s in np.linspace(max(0, run - 5), run, 40)] if run else None
    bloch(g, 640, 600, 330, v, axis=(0, 0, 1), axis_label="z", trail=trail)
    g.text(1100, 300, "H = (ℏω/2)·Z", 54, FG, ease(t, b[1]), anchor=0)
    g.text(1100, 400, "U = e^(−iHt/ℏ) = e^(−iωt·Z/2)", 46, FG, ease(t, b[1] + 1.5), anchor=0)
    g.text(1100, 500, "= R_Z(ωt)", 60, ORANGE, ease(t, b[1] + 3), anchor=0, bold=True)
    g.text(1100, 680, "la flèche tourne autour de z, sans s'arrêter", 40, FG, ease(t, b[2]), anchor=0)
    g.text(1100, 760, "sa hauteur ne change pas :", 40, FG, ease(t, b[2] + 1.5), anchor=0)
    g.text(1100, 830, "p(0) = cos²(30°) = 3/4, constant", 44, TEAL, ease(t, b[2] + 2.5), anchor=0, math_=True)


def s8_rabi(g, t, b):
    title_bar(g, "H ∝ X : l'oscillation de Rabi")
    run = max(0.0, t - b[0] - 1.5)
    w = 0.85
    v = rotate((0, 0, 1), (1, 0, 0), w * run)
    trail = [rotate((0, 0, 1), (1, 0, 0), w * s) for s in np.linspace(max(0, run - 3.6), run, 40)] if run else None
    bloch(g, 560, 600, 300, v, axis=(1, 0, 0), axis_label="x", trail=trail)
    x0, x1, y0, sc = 1020, 1800, 760, 380  # graphe de p(1) en fonction du temps
    a = ease(t, b[1])
    g.line(x0, y0, x1, y0, MUTED, a, 2)
    g.line(x0, y0, x0, y0 - sc - 20, MUTED, a, 2)
    g.text(x0 - 15, y0 - sc, "1", 34, MUTED, a, anchor=1)
    g.text(x0 - 15, y0, "0", 34, MUTED, a, anchor=1)
    g.text(x0 - 30, y0 - sc / 2, "p(1)", 36, ORANGE, a, anchor=1)
    g.text(x1, y0 + 40, "temps", 34, MUTED, a, anchor=1)
    span = 15.0
    if run > 0 and a > 0:
        cr = g.cr
        g.color(ORANGE, a)
        cr.set_line_width(4)
        for i, s in enumerate(np.linspace(0, min(run, span), 200)):
            x = x0 + (x1 - x0) * s / span
            (cr.move_to if i == 0 else cr.line_to)(x, y0 - sc * math.sin(w * s / 2) ** 2)
        cr.stroke()
    g.text(1410, 860, "|0⟩ → |1⟩ → |0⟩ → …", 50, FG, ease(t, b[1] + 1))
    g.text(1410, 960, "laser allumé le temps d'un demi-tour = porte X", 40, TEAL, ease(t, b[2] + 1.5), bold=True)


def s8_gate(g, t, b):
    title_bar(g, "Une porte = un hamiltonien appliqué pendant un temps")
    a = ease(t, 0)
    g.line(200, 560, 1720, 560, MUTED, a, 3)
    g.text(1720, 610, "temps", 34, MUTED, a, anchor=1)
    k = ease(t, b[0] + 1, 1.5)
    g.box(600, 360, mix(0, 520, k), 200, ORANGE_BG, ORANGE, a, 6)
    g.text(860, 320, "impulsion laser : H(t)", 40, ORANGE, ease(t, b[0] + 1.5))
    g.text(860, 610, "durée t", 38, ORANGE, ease(t, b[0] + 2.5))
    g.arrow(860, 680, 860, 770, ease(t, b[0] + 3), TEAL)
    gate(g, 860, 840, "X", ease(t, b[0] + 3.4))
    g.text(1200, 840, "U = e^(−iHt/ℏ)", 46, TEAL, ease(t, b[0] + 3.4), anchor=0)
    g.text(960, 990, "Pasqal (analogique) : on programme directement H(t), et U en découle", 40, FG, ease(t, b[1] + 1))


def s8_traps(g, t, b):
    title_bar(g, "Deux pièges de la diapo")
    for i, (head, lines) in enumerate((
            ("H diagonal ?", ["seulement dans la base de ses états propres", "dans la base de calcul : souvent des termes",
                              "hors diagonale (comme X)"]),
            ("H qui dépend du temps", ["la formule avec ∫H(t)dt n'est exacte", "que si H(t) commute avec H(t')",
                                       "à retenir : l'évolution reste unitaire"]))):
        a = ease(t, b[i])
        x = 120 + i * 860
        g.box(x, 260, 820, 560, SURF, ORANGE, a)
        g.text(x + 410, 340, head, 50, ORANGE, a, bold=True)
        for j, s in enumerate(lines):
            g.text(x + 60, 470 + j * 90, s, 38, TEAL if j == 2 and i == 1 else FG, ease(t, b[i] + 0.6 + j * 0.4), anchor=0)


def s8_recap(g, t, b):
    title_bar(g, "En résumé")
    for i, (s, c) in enumerate((("Schrödinger : la vitesse de l'état à chaque instant", FG),
                                ("U = e^(−iHt/ℏ) : le trajet complet", FG),
                                ("H hermitien ⟹ U unitaire : réversible, norme conservée", FG),
                                ("l'énergie décide de la rotation (précession, Rabi)", TEAL))):
        g.text(960, 340 + i * 130, s, 50, c, ease(t, b[0] + i * 1.2), bold=i == 3)


VS = [
    (make_title(3, "L'équation de Schrödinger", "le 2e postulat, vu instant par instant"),
     [("Troisième vidéo : l'équation de Schrödinger.", "Troisième vidéo : l'équation de Schrödinger.")]),
    (s8_two, ["Le deuxième postulat a deux formes. La première, tu la connais : une matrice unitaire U fait passer "
              "l'état d'un instant à un autre. C'est la vision par étapes, celle des circuits.",
              "La deuxième, c'est l'équation de Schrödinger. Elle dit exactement la même chose, mais instant par instant."]),
    (s8_read, [("À gauche, d|ψ⟩/dt : la vitesse de l'état.",
                "À gauche, la dérivée de ket psi par rapport au temps : c'est la vitesse de l'état, la façon dont la "
                "flèche bouge à cet instant précis."),
               ("À droite, H : le hamiltonien, la matrice de l'énergie.",
                "À droite, H, le hamiltonien : la matrice qui représente l'énergie du système."),
               ("Devant : iℏ. ℏ est une constante, le i rend le mouvement tournant.",
                "Et devant, i fois h barre. H barre est la constante de Planck réduite, et le i rend le mouvement "
                "tournant, au lieu de faire grandir ou rétrécir la flèche."),
               ("L'énergie décide de la direction et de la vitesse de rotation.",
                "L'équation dit donc : c'est l'énergie qui décide dans quelle direction, et à quelle vitesse, la flèche tourne.")]),
    (s8_car, [("Image : une voiture. Schrödinger = sa vitesse à chaque instant.",
               "Prenons une image : une voiture. L'équation de Schrödinger, c'est sa vitesse, à chaque instant du trajet."),
              ("U = le trajet complet. Intégrer les vitesses donne U = e^(−iHt/ℏ).",
               "La matrice U, c'est le trajet complet, du départ à l'arrivée. Additionner toutes ces petites vitesses, "
               "c'est intégrer. Et on obtient : U égale exponentielle de moins i H t sur h barre.")]),
    (s8_energy, [("H est hermitien : ses valeurs propres, réelles, sont les niveaux d'énergie.",
                  "Le hamiltonien est hermitien : il est égal à son adjoint. Conséquence : ses valeurs propres sont "
                  "réelles. Ce sont les niveaux d'énergie du système : E zéro, l'état fondamental, puis E un, et ainsi de suite."),
                 ("H hermitien ⟹ e^(−iHt/ℏ) unitaire : les deux formes sont équivalentes.",
                  "Et quand H est hermitien, l'exponentielle de moins i H t sur h barre est toujours unitaire. "
                  "Les deux formes du postulat disent donc exactement la même chose.")]),
    (s8_diag, [("Cas simple : H diagonal, avec E₀ et E₁.",
                "Prenons le cas le plus simple : H est diagonal, avec E zéro et E un sur la diagonale."),
               ("Chaque amplitude tourne dans le plan complexe, à une vitesse liée à son énergie.",
                "Alors chaque amplitude tourne simplement dans le plan complexe, chacune à sa propre vitesse, "
                "proportionnelle à son énergie."),
               ("Les longueurs ne changent pas : probabilités constantes. Seule la phase relative tourne.",
                "Les longueurs, elles, ne changent pas : les probabilités restent les mêmes. Seule la phase relative "
                "entre les deux amplitudes tourne.")]),
    (s8_prec, [("Une phase relative qui tourne = une rotation autour de z.",
                "Et une phase relative qui tourne, sur la sphère de Bloch, c'est une rotation autour de l'axe z."),
               ("H = (ℏω/2)·Z : les ℏ se simplifient, U = R_Z(ωt).",
                "Prenons H égal à h barre oméga sur deux, fois Z. Dans la formule, les h barre se simplifient, et U "
                "devient exactement la rotation R Z, d'angle oméga t."),
               ("La flèche tourne autour de z sans s'arrêter : la précession. Sa hauteur, donc p(0), est constante.",
                "La flèche tourne autour de z, à vitesse constante, sans jamais s'arrêter : c'est la précession. "
                "Sa hauteur, donc la probabilité de mesurer zéro, ne change pas.")]),
    (s8_rabi, [("Avec H ∝ X, la flèche tourne autour de l'axe x.",
                "Changeons d'hamiltonien : H proportionnel à X. Cette fois, la flèche tourne autour de l'axe x."),
               ("|0⟩ part vers |1⟩, puis revient : p(1) oscille. C'est l'oscillation de Rabi.",
                "Ket zéro part vers ket un, l'atteint, puis revient, et recommence. La probabilité de mesurer un "
                "oscille : c'est l'oscillation de Rabi."),
               ("C'est ce que fait un laser sur un atome. Un demi-tour exact = une porte X.",
                "C'est exactement ce que fait un laser sur un atome. Laisse-le allumé le temps d'un demi-tour, "
                "et tu obtiens une porte X.")]),
    (s8_gate, [("Une porte = un hamiltonien appliqué pendant un temps bien choisi.",
                "Voilà le lien avec les circuits : une porte, c'est un hamiltonien qu'on a laissé agir pendant un "
                "temps bien choisi."),
               ("Chez Pasqal, on programme directement H(t) avec des impulsions laser.",
                "Sur une machine analogique comme celles de Pasqal, on ne programme même plus des portes : on "
                "programme directement H de t, avec des impulsions laser, et U en découle.")]),
    (s8_traps, [("Piège 1 : H n'est diagonal que dans sa propre base.",
                 "Deux pièges dans la diapo. D'abord, H n'est diagonal que dans la base de ses états propres. "
                 "Dans la base de calcul, il a en général des termes hors de la diagonale, comme X."),
                ("Piège 2 : avec H(t), la formule à l'intégrale n'est pas toujours exacte. L'évolution reste unitaire.",
                 "Ensuite, quand H change avec le temps, la formule avec l'intégrale n'est exacte que dans des cas "
                 "particuliers. Ce qu'il faut retenir : l'évolution reste unitaire.")]),
    (s8_recap, [("Schrödinger donne la vitesse, U le trajet, et l'énergie décide de la rotation.",
                 "En résumé : Schrödinger donne la vitesse, U donne le trajet, et l'énergie décide de la rotation.")]),
]

VIDEOS = {"1-portes": V1, "2-cnot": V2, "3-schrodinger": VS, "4-mesure": V3, "5-esperance": V4, "6-ecart-type": V5}


# ---------------------------------------------------------------- voix (Gemini TTS, comme gemini.py)

def spoken_text(s):
    """Ce que Gemini doit lire : les kets en toutes lettres."""
    for a, b in (("|0⟩", "ket zéro"), ("|1⟩", "ket un"), ("|+⟩", "ket plus"), ("|−⟩", "ket moins"), ("θ", "thêta"),
                 ("|ψ⟩", "ket psi"), ("ℏ", "h barre"), ("ω", "oméga")):
        s = s.replace(a, b)
    return s


def cached(text, cache):
    return os.path.join(cache, hashlib.sha256((MODEL + VOICE + STYLE + text).encode()).hexdigest()[:16] + ".wav")


def gemini(text, cache):
    path = cached(text, cache)
    if os.path.exists(path):
        return path
    key = env("GEMINI_API_KEY")
    if not key:
        sys.exit("GEMINI_API_KEY is not set (put it in .env)")
    body = {"model": MODEL, "response_format": {"type": "audio"},
            "input": [{"type": "user_input", "content": [
                {"type": "text", "text": text, "annotations": [{"type": "speech_metadata", "style": STYLE}]}]}],
            "generation_config": {"speech_config": [{"voice": VOICE}]}}
    request = urllib.request.Request(env("GEMINI_URL", "https://generativelanguage.googleapis.com") + "/v1beta/interactions",
                                     json.dumps(body).encode(), {"x-goog-api-key": key, "Content-Type": "application/json"})
    for left in (3, 2, 1, 0):
        try:
            with urllib.request.urlopen(request, timeout=180) as r:
                answer = json.load(r)
            break
        except urllib.error.HTTPError as e:
            error = e.read().decode(errors="replace")
            wait = re.search(r"retry in (\d+)", error)
            if e.code != 429 or not left or not wait or int(wait[1]) > 90:
                sys.exit(f"Gemini {e.code}: {error[:600]}")
            print(f"limit reached, waiting {wait[1]} s", flush=True)
            time.sleep(int(wait[1]) + 1)
        except urllib.error.URLError as e:
            sys.exit(f"Gemini: {e.reason}")
    sound = None
    for step in answer.get("steps", []):
        for part in step.get("content", []) if step.get("type") == "model_output" else []:
            if part.get("type") == "audio":
                sound = base64.b64decode(part["data"])
    if sound is None:
        sys.exit(f"Gemini gave no sound: {json.dumps(answer)[:600]}")
    raw = path + ".raw"
    with open(raw, "wb") as f:
        f.write(sound)
    # quel que soit le format rendu, on le ramène en WAV 48 kHz mono 16 bits
    fmt = [] if sound[:4] in (b"RIFF", b"ID3\x03", b"OggS") or sound[:3] == b"ID3" else ["-f", "s16le", "-ar", "24000", "-ac", "1"]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *fmt, "-i", raw, "-ar", str(RATE), "-ac", "1",
                    "-c:a", "pcm_s16le", path + ".tmp.wav"], check=True)
    os.replace(path + ".tmp.wav", path)
    os.remove(raw)
    print("voix :", text[:60], flush=True)
    return path


def read_wav(path):
    with wave.open(path) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2)
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def write_wav(path, a):
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(a.tobytes())


CHUNK = 1400  # caractères par requête : assez peu pour que Gemini dise tout, assez pour économiser le quota


def batch(scenes, cache):
    """Les phrases pas encore dites, par lots (le quota gratuit est de 10 requêtes par jour) : dans chaque lot,
    séparées par de longues pauses, puis recoupées aux plus longs silences et rangées dans le cache, phrase par phrase."""
    texts = [spoken_text(b[1] if isinstance(b, tuple) else b) for _, beats in scenes for b in beats]
    missing = [s for s in texts if not os.path.exists(cached(s, cache))]
    lots, lot = [], []
    for s in missing:
        if lot and sum(len(x) for x in lot) + len(s) > CHUNK:
            lots.append(lot)
            lot = []
        lot.append(s)
    for lot in lots + [lot]:
        if len(lot) > 1:
            split(lot, cache)


def split(missing, cache):
    whole = read_wav(gemini(" <long pause> ".join(missing), cache))
    win = int(0.02 * RATE)
    loud = np.abs(whole[:len(whole) // win * win].astype(np.int32)).reshape(-1, win).max(1) > 600
    gaps, start = [], None  # silences : (longueur, début, fin) en fenêtres
    for i, v in enumerate(loud):
        if not v and start is None:
            start = i
        if v and start is not None:
            if start > 0:
                gaps.append((i - start, start, i))
            start = None
    cuts = sorted(sorted(gaps, reverse=True)[:len(missing) - 1], key=lambda g: g[1])
    if len(cuts) != len(missing) - 1:
        sys.exit(f"cannot split the batch: {len(cuts) + 1} pieces for {len(missing)} sentences")
    bounds = [0] + [((a + b) // 2) * win for _, a, b in cuts] + [len(whole)]
    for s, a, b in zip(missing, bounds, bounds[1:]):
        write_wav(cached(s, cache), whole[a:b])
    print(f"lot découpé en {len(missing)} phrases (pauses les plus courtes retenues : "
          f"{min(c[0] for c in cuts) * 0.02:.2f} s)", flush=True)


SILENT = False  # --silent : sans voix, au rythme de lecture des sous-titres (quand le quota Gemini est épuisé)
READ = 12  # caractères lus par seconde en mode --silent


def speak(text, cache):
    if SILENT and not os.path.exists(cached(spoken_text(text), cache)):
        return np.zeros(int((len(text) / READ + 0.6) * RATE), np.int16)
    with wave.open(gemini(spoken_text(text), cache)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (RATE, 1, 2)
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    # couper les silences de début et de fin, pour garder le rythme
    loud = np.nonzero(np.abs(a) > 600)[0]
    if len(loud):
        a = a[max(0, loud[0] - int(0.05 * RATE)):loud[-1] + int(0.12 * RATE)]
    return a


def build_timeline(scenes, cache):
    timeline, cues, audio, now = [], [], [], 0.0

    def add(samples):
        nonlocal now
        audio.append(samples)
        now += len(samples) / RATE

    def silence(seconds):
        add(np.zeros(int(seconds * RATE), np.int16))

    for draw, beats in scenes:
        start, at = now, []
        silence(LEAD)
        for i, beat in enumerate(beats):
            caption, spoken = beat if isinstance(beat, tuple) else (beat, beat)
            if i:
                silence(GAP)
            at.append(now - start)
            begin = now
            add(speak(spoken, cache))
            cues.append((begin, now, caption))
        silence(TAIL)
        timeline.append((draw, start, now, at))
    return timeline, cues, np.concatenate(audio)


def draw_frame(g, t, timeline):
    g.clear()
    draw, start, end, at = next((s for s in timeline if s[1] <= t < s[2]), timeline[-1])
    alpha = min(ease(t, start, 0.3), 1 - ease(t, end - 0.3, 0.3))
    g.cr.push_group()
    draw(g, t - start, at)
    g.cr.pop_group_to_source()
    g.cr.paint_with_alpha(alpha)


def stamp(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def render(name, scenes, out, cache, stills):
    if not SILENT:
        batch(scenes, cache)
    timeline, cues, audio = build_timeline(scenes, cache)
    g = Canvas(W, H)
    if stills:
        os.makedirs(stills, exist_ok=True)
        for i, (_, stop, _) in enumerate(cues):
            draw_frame(g, stop - 0.05, timeline)
            g.surface.write_to_png(os.path.join(stills, f"{name}-{i:02}.png"))
        return
    base = os.path.join(out, f"cours4-{name}")
    with open(base + ".vtt", "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n")
        for i, (begin, stop, caption) in enumerate(cues, 1):
            f.write(f"{i}\n{stamp(begin)} --> {stamp(stop + GAP / 2)}\n{caption}\n\n")
    voice_wav = os.path.join(cache, f"{name}.wav")
    with wave.open(voice_wav, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(audio.tobytes())
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-i", voice_wav, "-af", "loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-c:v", "libx264",
         "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
         "-movflags", "+faststart", base + ".mp4"], stdin=subprocess.PIPE)
    for n in range(int(len(audio) / RATE * FPS)):
        draw_frame(g, n / FPS, timeline)
        g.surface.flush()
        ffmpeg.stdin.write(g.surface.get_data())
    ffmpeg.stdin.close()
    if ffmpeg.wait():
        sys.exit("ffmpeg failed")
    print(f"{base}.mp4 ({len(audio) / RATE:.0f} s)", flush=True)


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="environment: GEMINI_API_KEY (or in .env, see gemini.py). Needs ffmpeg, pycairo, numpy.\n"
               "One Gemini request per sentence, cached: a sentence already said is not asked again.\n\n"
               "example:\n  python videos/cours4_video.py all --out ~/Videos/cours4")
    p.add_argument("video", choices=[*VIDEOS, "all"])
    p.add_argument("--out", default=".", help="directory of the MP4 and VTT files (default: current)")
    p.add_argument("--cache", default=os.path.expanduser("~/.cache/yt-publisher/cours4"))
    p.add_argument("--stills", metavar="DIR", help="only write one PNG per sentence into DIR, to check the layout")
    p.add_argument("--silent", action="store_true",
                   help="no Gemini request: a mute video paced for reading its subtitles "
                        "(sentences already in the cache keep their voice)")
    a = p.parse_args()
    global SILENT
    SILENT = a.silent
    os.makedirs(a.cache, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    for name in VIDEOS if a.video == "all" else [a.video]:
        render(name, VIDEOS[name], a.out, a.cache, a.stills)
    return 0


if __name__ == "__main__":
    sys.exit(main())
