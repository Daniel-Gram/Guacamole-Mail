"""Send animation: Guac the avocado folds your mail into an envelope and bats it
away with a tortilla chip.

Everything is drawn with QPainter on a 400x300 "stage" that is scaled to fit the
window, so no image files are needed.
"""

import math
import random

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from views import theme

DURATION_MS = 2900
STAGE_W, STAGE_H = 400, 300

# Colors
SKIN = QColor("#3B5323")
FLESH = QColor("#C5DE7A")
FLESH_LIGHT = QColor("#E4EFB2")
PIT = QColor("#8B5A2B")
PIT_DARK = QColor("#6E4520")
PIT_SHINE = QColor("#B07A45")
CHIP = QColor("#EBBE52")
CHIP_EDGE = QColor("#C98E2B")
CHIP_SPECK = QColor("#B97A26")
PAPER = QColor("#FFFFFF")
PAPER_BACK = QColor("#EFE9D8")
PAPER_EDGE = QColor("#CFC8B0")
INK = QColor("#C9C4B2")
CHEEK = QColor(232, 120, 110, 120)
BURST = QColor("#F4D35E")
GUAC = [QColor("#9BC53D"), QColor("#6A8E23"), QColor("#B5D86A")]

# Timeline (fractions of the whole animation)
FOLD1 = (0.12, 0.22)       # Bottom third folds up
FOLD2 = (0.22, 0.30)       # Top third folds down
ENVELOPE = (0.30, 0.38)    # Strip becomes an envelope, flap closes
SEAL = (0.36, 0.41)        # Pit sticker pops on
WINDUP = (0.40, 0.52)      # Toss + chip pulled back
SWING = (0.52, 0.585)      # Chip swings
FLIGHT_END = 0.86
JUMP = (0.62, 0.86)        # Happy hops
TEXT = (0.78, 0.92)        # "Sent!" pops in
FADE_OUT = (0.92, 1.0)

# Chip angles in degrees, clockwise from straight up
CHIP_REST, CHIP_BACK, CHIP_FOLLOW = 25.0, -18.0, 150.0
CHIP_HIT = 70.0

GROUND = 255.0
GUAC_X = 100.0
PAPER_CENTER = QPointF(232, 132)
PAPER_W, PAPER_H = 96.0, 120.0
HIT_POINT = QPointF(200, 188)
FLIGHT_CTRL = QPointF(330, 30)
FLIGHT_END_POINT = QPointF(470, -60)


# --- Easing helpers -----------------------------------------------------------
def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def phase(t, span):
    start, end = span
    return clamp((t - start) / (end - start))


def ease_out_cubic(p):
    return 1 - (1 - p) ** 3


def ease_in_out(p):
    return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def ease_out_back(p, s=1.9):
    p -= 1
    return 1 + (s + 1) * p ** 3 + s * p ** 2


def lerp(a, b, p):
    return a + (b - a) * p


def bezier(p0, p1, p2, p):
    a = (1 - p) ** 2
    b = 2 * (1 - p) * p
    c = p ** 2
    return QPointF(a * p0.x() + b * p1.x() + c * p2.x(), a * p0.y() + b * p1.y() + c * p2.y())


# Moment the chip passes CHIP_HIT during the swing (solves the ease-out curve)
_hit_frac = (CHIP_HIT - CHIP_BACK) / (CHIP_FOLLOW - CHIP_BACK)
T_HIT = SWING[0] + (1 - (1 - _hit_frac) ** (1 / 3)) * (SWING[1] - SWING[0])


class SendAnimation(QWidget):
    """Transparent overlay played on top of the main window when a mail is sent."""

    def __init__(self, parent):
        super().__init__(parent)
        self.t = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to skip")
        self.setGeometry(parent.rect())
        parent.installEventFilter(self)

        rng = random.Random(7)
        self.splats = [
            (rng.uniform(-2.6, 0.6), rng.uniform(70, 150), rng.uniform(3, 7), rng.choice(GUAC))
            for _ in range(11)
        ]

        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setDuration(DURATION_MS)
        self.anim.setEasingCurve(QEasingCurve.Type.Linear)
        self.anim.valueChanged.connect(self._tick)
        self.anim.finished.connect(self.finish)

    # --- Control -------------------------------------------------------------
    def start(self):
        self.raise_()
        self.show()
        self.setFocus()
        self.anim.start()

    def finish(self):
        if self.anim.state() == QVariantAnimation.State.Running:
            self.anim.stop()
        self.parent().removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def set_progress(self, t):
        """Used by tests/previews to render a single frame."""
        self.t = t
        self.update()

    def _tick(self, value):
        self.t = float(value)
        self.update()

    def eventFilter(self, obj, event):
        if obj is self.parent() and event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def mousePressEvent(self, _event):
        self.finish()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Space, Qt.Key.Key_Return):
            self.finish()

    # --- Painting ------------------------------------------------------------
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint_frame(painter, self.width(), self.height(), self.t)
        painter.end()

    def paint_frame(self, painter, width, height, t):
        alpha = clamp(t / 0.06) * (1 - ease_in_out(phase(t, FADE_OUT)))
        painter.setOpacity(alpha)
        veil = QColor(theme.CREAM)
        veil.setAlpha(225)
        painter.fillRect(QRectF(0, 0, width, height), veil)

        scale = min(width / STAGE_W, height / STAGE_H) * 0.92
        painter.translate((width - STAGE_W * scale) / 2, (height - STAGE_H * scale) / 2)
        painter.scale(scale, scale)

        self.draw_ground(painter, t)
        self.draw_mail(painter, t)
        self.draw_guac(painter, t)
        self.draw_impact(painter, t)
        self.draw_sent_text(painter, t)

    # Ground shadow + a little "table" line
    def draw_ground(self, painter, t):
        x, lift = self.guac_position(t)
        painter.setPen(Qt.PenStyle.NoPen)
        shadow = QColor(47, 62, 30, int(55 * (1 - clamp(lift / 60) * 0.6)))
        painter.setBrush(shadow)
        w = 70 * (1 - clamp(lift / 60) * 0.35)
        painter.drawEllipse(QPointF(x, GROUND + 4), w / 2, 7)

    # --- Guac ----------------------------------------------------------------
    def guac_position(self, t):
        """Returns (x, lift) where lift is how far Guac is above the ground."""
        hop_in = phase(t, (0.0, 0.12))
        x = lerp(-60, GUAC_X, ease_out_cubic(hop_in))
        lift = abs(math.sin(hop_in * math.pi * 2)) * 18 * (1 - hop_in)
        jump = phase(t, JUMP)
        if 0 < jump < 1:
            lift += abs(math.sin(jump * math.pi * 2)) * 26 * (1 - jump * 0.3)
        return x, lift

    def chip_angle(self, t):
        if t < WINDUP[0]:
            return CHIP_REST
        if t < SWING[0]:
            return lerp(CHIP_REST, CHIP_BACK, ease_in_out(phase(t, WINDUP)))
        if t < SWING[1]:
            return lerp(CHIP_BACK, CHIP_FOLLOW, ease_out_cubic(phase(t, SWING)))
        back = ease_in_out(phase(t, (0.66, 0.80)))
        return lerp(CHIP_FOLLOW, CHIP_REST, back)

    def draw_guac(self, painter, t):
        x, lift = self.guac_position(t)
        ground = GROUND - lift

        # Squash while winding up, stretch while swinging/jumping
        wind = phase(t, WINDUP)
        swing = phase(t, SWING)
        sx, sy = 1.0, 1.0
        if 0 < wind and swing == 0:
            sx, sy = 1 + 0.06 * wind, 1 - 0.07 * wind
        elif 0 < swing < 1:
            sx, sy = 1 - 0.04, 1 + 0.05
        if lift > 2:
            sx, sy = 0.96, 1.05

        happy = JUMP[0] < t
        squint = WINDUP[0] + 0.04 < t < T_HIT + 0.02

        # While winding up, the chip is pulled back behind Guac's head
        behind = self.chip_angle(t) < -30  # only if pulled far back
        if behind:
            self.draw_right_arm(painter, t, x, ground)

        painter.save()
        painter.translate(x, ground)
        painter.scale(sx, sy)

        # Feet
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SKIN)
        painter.drawEllipse(QPointF(-15, -2), 10, 5)
        painter.drawEllipse(QPointF(15, -2), 10, 5)

        # Body drawn in the logo's 64x64 coordinates
        painter.save()
        painter.scale(1.9, 1.9)
        painter.translate(-32, -62)
        self.draw_body(painter, happy, squint)
        painter.restore()

        # Left arm: on the hip normally, waving while happy
        pen = QPen(SKIN, 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        shoulder_l = QPointF(-27, -45)
        if happy:
            wave = math.sin(t * 60) * 8
            hand_l = QPointF(-46, -86 + wave)
            painter.drawLine(shoulder_l, hand_l)
        else:
            path = QPainterPath(shoulder_l)
            path.lineTo(-42, -32)
            path.lineTo(-30, -22)
            painter.drawPath(path)
            hand_l = QPointF(-30, -22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SKIN)
        painter.drawEllipse(hand_l, 4.5, 4.5)
        painter.restore()

        if not behind:
            self.draw_right_arm(painter, t, x, ground)

    def draw_right_arm(self, painter, t, x, ground):
        # Right arm + chip are drawn in stage coordinates (not squashed)
        pivot = QPointF(x + 40, ground - 40)
        shoulder_r = QPointF(x + 26, ground - 47)
        angle = self.chip_angle(t)
        self.draw_swing_lines(painter, pivot, t)
        self.draw_chip(painter, pivot, angle)
        painter.setPen(QPen(SKIN, 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(shoulder_r, pivot)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SKIN)
        painter.drawEllipse(pivot, 5, 5)

    def draw_body(self, painter, happy, squint):
        outer = QPainterPath(QPointF(32, 3))
        outer.cubicTo(22, 3, 18.5, 15, 16.5, 25.5)
        outer.cubicTo(14, 37.5, 10, 43, 11.5, 51.5)
        outer.cubicTo(13, 59.5, 21.5, 62, 32, 62)
        outer.cubicTo(42.5, 62, 51, 59.5, 52.5, 51.5)
        outer.cubicTo(54, 43, 50, 37.5, 47.5, 25.5)
        outer.cubicTo(45.5, 15, 42, 3, 32, 3)
        inner = QPainterPath(QPointF(32, 7.5))
        inner.cubicTo(24.5, 7.5, 21.5, 17.5, 20, 26.5)
        inner.cubicTo(17.8, 37.5, 14.5, 42.5, 15.7, 50.5)
        inner.cubicTo(17, 57, 23.5, 58.5, 32, 58.5)
        inner.cubicTo(40.5, 58.5, 47, 57, 48.3, 50.5)
        inner.cubicTo(49.5, 42.5, 46.2, 37.5, 44, 26.5)
        inner.cubicTo(42.5, 17.5, 39.5, 7.5, 32, 7.5)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SKIN)
        painter.drawPath(outer)
        painter.setBrush(FLESH)
        painter.drawPath(inner)
        painter.setBrush(FLESH_LIGHT)
        painter.drawEllipse(QPointF(32, 34), 11, 18)

        # Pit belly
        painter.setBrush(PIT)
        painter.setPen(QPen(PIT_DARK, 1.2))
        painter.drawEllipse(QPointF(32, 44), 9.5, 9.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PIT_SHINE)
        painter.drawEllipse(QPointF(28.8, 40.8), 2.8, 1.9)

        # Cheeks
        painter.setBrush(CHEEK)
        painter.drawEllipse(QPointF(24.2, 29.5), 2.6, 1.6)
        painter.drawEllipse(QPointF(39.8, 29.5), 2.6, 1.6)

        # Eyes
        eye_pen = QPen(SKIN, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        if happy:
            painter.setPen(eye_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for ex in (27.3, 36.7):
                path = QPainterPath(QPointF(ex - 2.4, 25.6))
                path.quadTo(ex, 21.8, ex + 2.4, 25.6)
                painter.drawPath(path)
        elif squint:
            painter.setPen(eye_pen)
            painter.drawLine(QPointF(25, 24.5), QPointF(29.6, 25.4))
            painter.drawLine(QPointF(39, 24.5), QPointF(34.4, 25.4))
        else:
            for ex in (27.3, 36.7):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("white"))
                painter.drawEllipse(QPointF(ex, 24.5), 2.9, 3.3)
                painter.setBrush(QColor("#1F2A14"))
                painter.drawEllipse(QPointF(ex + 0.6, 25.0), 1.7, 2.0)
                painter.setBrush(QColor("white"))
                painter.drawEllipse(QPointF(ex + 1.1, 24.1), 0.6, 0.6)

        # Mouth
        painter.setPen(QPen(SKIN, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if happy:
            painter.setBrush(QColor("#7A2E2E"))
            mouth = QPainterPath(QPointF(29.2, 29.6))
            mouth.quadTo(32, 34.6, 34.8, 29.6)
            mouth.closeSubpath()
            painter.drawPath(mouth)
        elif squint:
            painter.drawLine(QPointF(30.2, 31), QPointF(33.8, 30.4))
        else:
            mouth = QPainterPath(QPointF(30, 30))
            mouth.quadTo(32, 32.2, 34, 30)
            painter.drawPath(mouth)

    def draw_chip(self, painter, pivot, angle):
        painter.save()
        painter.translate(pivot)
        painter.rotate(angle)
        chip = QPainterPath(QPointF(-13, -4))
        chip.lineTo(13, -4)
        chip.lineTo(1.5, -84)
        chip.lineTo(-1.5, -84)
        chip.closeSubpath()
        painter.setPen(QPen(CHIP_EDGE, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(CHIP)
        painter.drawPath(chip)
        # Salt and toasty specks
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(CHIP_SPECK)
        for sx, sy in ((-4, -16), (5, -24), (-1, -38), (3, -52), (-2, -64), (6, -12)):
            painter.drawEllipse(QPointF(sx, sy), 1.2, 1.2)
        painter.setBrush(QColor(255, 255, 255, 170))
        for sx, sy in ((2, -20), (-5, -30), (1, -46)):
            painter.drawEllipse(QPointF(sx, sy), 0.9, 0.9)
        # A blob of guac on the tip
        painter.setBrush(GUAC[0])
        painter.drawEllipse(QPointF(0, -76), 4.5, 3.5)
        painter.restore()

    def draw_swing_lines(self, painter, pivot, t):
        p = phase(t, (SWING[0], SWING[1] + 0.04))
        if not 0 < p < 1:
            return
        fade = 1 - p
        for i, radius in enumerate((62, 74, 86)):
            color = QColor(theme.TEXT_MUTED)
            color.setAlphaF(0.55 * fade)
            painter.setPen(QPen(color, 2.2 - i * 0.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rect = QRectF(pivot.x() - radius, pivot.y() - radius, radius * 2, radius * 2)
            # Qt arcs: 0 deg = 3 o'clock, counter-clockwise, in 1/16 degrees
            start = 90 - CHIP_BACK - 20
            span = -(min(self.chip_angle(t), CHIP_FOLLOW) - CHIP_BACK) * 0.8
            painter.drawArc(rect, int(start * 16), int(span * 16))

    # --- Mail ------------------------------------------------------------------
    def draw_mail(self, painter, t):
        if t < ENVELOPE[0]:
            self.draw_folding_paper(painter, t)
            return
        if t < T_HIT:
            toss = phase(t, (WINDUP[0], T_HIT))
            eased = ease_in_out(toss)
            close = ease_in_out(phase(t, ENVELOPE))
            height = lerp(PAPER_H / 3, 60, ease_out_cubic(phase(t, ENVELOPE)))
            cx = lerp(PAPER_CENTER.x(), HIT_POINT.x(), eased)
            cy = lerp(PAPER_CENTER.y(), HIT_POINT.y(), eased) - math.sin(toss * math.pi) * 55
            scale = lerp(1.0, 0.62, eased)
            rot = math.sin(toss * math.pi) * -14
            self.draw_envelope(painter, QPointF(cx, cy), height, close, phase(t, SEAL), rot, scale)
            return
        flight = phase(t, (T_HIT, FLIGHT_END))
        if flight >= 1:
            self.draw_sparkle(painter, t)
            return
        eased = ease_out_cubic(flight) * 0.35 + flight * 0.65
        # Dotted trail
        painter.setPen(Qt.PenStyle.NoPen)
        for k in range(1, 9):
            q = eased - k * 0.035
            if q <= 0:
                break
            dot = bezier(HIT_POINT, FLIGHT_CTRL, FLIGHT_END_POINT, q)
            color = QColor(theme.AVOCADO)
            color.setAlphaF(max(0.0, 0.5 - k * 0.055))
            painter.setBrush(color)
            painter.drawEllipse(dot, 2.6 - k * 0.2, 2.6 - k * 0.2)
        pos = bezier(HIT_POINT, FLIGHT_CTRL, FLIGHT_END_POINT, eased)
        self.draw_envelope(painter, pos, 60, 1, 1, 30 + eased * 660, lerp(0.62, 0.25, eased))
        self.draw_sparkle(painter, t)

    def draw_folding_paper(self, painter, t):
        cx, cy = PAPER_CENTER.x(), PAPER_CENTER.y()
        left = cx - PAPER_W / 2
        top = cy - PAPER_H / 2
        third = PAPER_H / 3
        p1 = ease_in_out(phase(t, FOLD1))
        p2 = ease_in_out(phase(t, FOLD2))
        appear = ease_out_back(phase(t, (0.03, 0.12)), 1.4)
        if appear <= 0:
            return

        painter.save()
        painter.translate(cx, cy)
        painter.scale(appear, appear)
        painter.translate(-cx, -cy)

        # Top third (folds down in stage 2)
        crease2 = top + third
        g = third * math.cos(math.pi * p2)
        if g >= 0:
            self.draw_sheet(painter, left, crease2 - g, PAPER_W, g, front=True, squash=g / third)
        # Middle third never moves
        self.draw_sheet(painter, left, crease2, PAPER_W, third, front=True)

        # Bottom third (folds up in stage 1)
        crease1 = top + 2 * third
        f = third * math.cos(math.pi * p1)
        if f >= 0:
            self.draw_sheet(painter, left, crease1, PAPER_W, f, front=True, squash=f / third)
        else:
            self.draw_sheet(painter, left, crease1 + f, PAPER_W, -f, front=False)
        if g < 0:
            self.draw_sheet(painter, left, crease2, PAPER_W, -g, front=False)
        painter.restore()

    def draw_sheet(self, painter, x, y, w, h, front=True, squash=1.0):
        if h <= 0.3:
            return
        painter.setPen(QPen(PAPER_EDGE, 1.2))
        painter.setBrush(PAPER if front else PAPER_BACK)
        painter.drawRect(QRectF(x, y, w, h))
        if front:
            # Text lines, squeezed along with the flap
            painter.setPen(QPen(INK, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            line_gap = 9 * squash
            yy = y + 8 * squash
            row = 0
            while line_gap > 1.5 and yy < y + h - 4 * squash:
                length = w - 22 - (row * 13 % 30)
                painter.drawLine(QPointF(x + 10, yy), QPointF(x + 10 + length, yy))
                yy += line_gap
                row += 1
        else:
            # Fold shading
            shade = QColor(0, 0, 0, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawRect(QRectF(x, y, w, min(h, 5)))

    def draw_envelope(self, painter, center, height, close, seal, rotation, scale):
        w, h = PAPER_W, height
        painter.save()
        painter.translate(center)
        painter.rotate(rotation)
        painter.scale(scale, scale)
        body = QRectF(-w / 2, -h / 2, w, h)

        painter.setPen(QPen(PAPER_EDGE, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(PAPER)
        painter.drawRoundedRect(body, 3, 3)
        # Lower "V" folds
        painter.drawLine(QPointF(-w / 2, h / 2), QPointF(-2, 4))
        painter.drawLine(QPointF(w / 2, h / 2), QPointF(2, 4))

        # Flap: open (pointing up) -> closed (pointing down)
        apex_y = lerp(-h / 2 - h * 0.55, h * 0.12, close)
        flap = QPolygonF([QPointF(-w / 2, -h / 2), QPointF(w / 2, -h / 2), QPointF(0, apex_y)])
        painter.setBrush(PAPER_BACK if close < 0.5 else QColor("#F7F3E7"))
        painter.drawPolygon(flap)

        # Avocado-pit seal
        if seal > 0:
            r = 8 * ease_out_back(seal, 2.4)
            painter.setPen(QPen(PIT_DARK, 1.2))
            painter.setBrush(PIT)
            painter.drawEllipse(QPointF(0, apex_y - 2), r, r)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(PIT_SHINE)
            painter.drawEllipse(QPointF(-r * 0.3, apex_y - 2 - r * 0.3), r * 0.3, r * 0.2)
        painter.restore()

    # --- Effects -----------------------------------------------------------------
    def draw_impact(self, painter, t):
        p = phase(t, (T_HIT, T_HIT + 0.16))
        if not 0 < p < 1:
            return
        # Guacamole splats flying out with a bit of gravity
        painter.setPen(Qt.PenStyle.NoPen)
        for angle, speed, size, color in self.splats:
            dist = speed * ease_out_cubic(p) * 0.55
            gx = HIT_POINT.x() + math.cos(angle) * dist
            gy = HIT_POINT.y() + math.sin(angle) * dist + 60 * p * p
            c = QColor(color)
            c.setAlphaF(1 - p)
            painter.setBrush(c)
            painter.drawEllipse(QPointF(gx, gy), size * (1 - p * 0.4), size * 0.8 * (1 - p * 0.4))

        # "THWACK!" burst
        pop = ease_out_back(clamp(p * 3), 2.2) * (1 - phase(t, (T_HIT + 0.11, T_HIT + 0.16)))
        if pop <= 0:
            return
        painter.save()
        painter.translate(HIT_POINT.x() + 20, HIT_POINT.y() - 52)
        painter.rotate(-9)
        painter.scale(pop, pop)
        points = []
        for i in range(24):
            r = 40 if i % 2 == 0 else 27
            a = i / 24 * math.tau
            points.append(QPointF(math.cos(a) * r * 1.35, math.sin(a) * r * 0.8))
        painter.setPen(QPen(PIT, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(BURST)
        painter.drawPolygon(QPolygonF(points))
        font = QFont()
        font.setPixelSize(17)
        font.setBold(True)
        font.setItalic(True)
        painter.setFont(font)
        painter.setPen(QColor(theme.SKIN))
        painter.drawText(QRectF(-50, -14, 100, 28), Qt.AlignmentFlag.AlignCenter, "THWACK!")
        painter.restore()

    def draw_sparkle(self, painter, t):
        p = phase(t, (FLIGHT_END - 0.1, FLIGHT_END + 0.06))
        if not 0 < p < 1:
            return
        pos = bezier(HIT_POINT, FLIGHT_CTRL, FLIGHT_END_POINT, 0.72)
        size = 14 * math.sin(p * math.pi)
        painter.save()
        painter.translate(pos)
        painter.rotate(p * 90)
        star = QPainterPath(QPointF(0, -size))
        for i in range(1, 8):
            a = i / 8 * math.tau - math.pi / 2
            r = size if i % 2 == 0 else size * 0.3
            star.lineTo(math.cos(a) * r, math.sin(a) * r)
        star.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(BURST)
        painter.drawPath(star)
        painter.restore()

    def draw_sent_text(self, painter, t):
        p = phase(t, TEXT)
        if p <= 0:
            return
        pop = ease_out_back(p, 2.0)
        painter.save()
        painter.translate(262, 82)
        painter.scale(pop, pop)
        font = QFont()
        font.setPixelSize(34)
        font.setBold(True)
        painter.setFont(font)
        # Soft shadow, then text
        painter.setPen(QColor(47, 62, 30, 60))
        painter.drawText(QRectF(-98, -26, 160, 56), Qt.AlignmentFlag.AlignCenter, "Sent!")
        painter.setPen(QColor(theme.AVOCADO_PRESSED))
        painter.drawText(QRectF(-100, -28, 160, 56), Qt.AlignmentFlag.AlignCenter, "Sent!")
        logo = theme.svg_pixmap(theme.AVOCADO_LOGO, 40)
        painter.drawPixmap(QRectF(58, -22, 40, 40), logo, QRectF(logo.rect()))
        font.setPixelSize(12)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT_MUTED))
        painter.drawText(QRectF(-100, 24, 200, 20), Qt.AlignmentFlag.AlignCenter, "Your mail is on its way")
        painter.restore()
