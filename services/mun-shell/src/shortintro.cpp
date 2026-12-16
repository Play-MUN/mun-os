#include "shortintro.h"

#include "shortintromark.h"

#include <QColor>
#include <QFont>
#include <QFontMetricsF>
#include <QLinearGradient>
#include <QPainter>
#include <QPainterPath>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <numeric>

#if defined(__ARM_NEON)
#include <arm_neon.h>
#endif

namespace {

// The design's screen and its constants.
constexpr double kW = 1920, kH = 1080;
constexpr double kSign = 0.6;            // the signature starts here
constexpr double kFlat = 0.58;           // the nebula's height to its width
constexpr double kPitch = 6.5;           // a lattice dot's pitch, design pixels
constexpr double kDotHalf = kPitch * 0.44;
constexpr double kCellsPerMm = 2.5;      // the mark on the lattice
constexpr double kLogoX = 62.6, kLogoY = 45.4;   // the mark's centre, mm
constexpr double kCrescentShift = 1.7;   // mm the crescent stands off, to leave the trademark sign its place
constexpr int kPieces = 96;
constexpr int kLevels = 6;
constexpr int kGridW = 256, kGridH = 64;
constexpr double kPi = 3.14159265358979323846;
// The dots' colour, and the glow: the picture blurred 12 px at a quarter of
// its size, screen-blended at one half.
constexpr double kYellow[3] = {255, 238, 6};
constexpr double kGlowSigma = 12;
constexpr double kGlowShare = 0.5;
// The blur's lines summed side by side (a multiple of a pixel's three channels).
constexpr int kBand = 48;

double clamp01(double k) { return std::min(1.0, std::max(0.0, k)); }
double ease(double k)
{
    k = clamp01(k);
    return k * k * (3 - 2 * k);
}
double ramp(double t, double a, double b) { return ease((t - a) / (b - a)); }
double mix(double a, double b, double k) { return a + (b - a) * k; }
// The design's hash: the fractional part of a large sine.
double hash(double a, double b)
{
    const double v = std::sin(a * 127.1 + b * 311.7) * 43758.5453;
    return v - std::floor(v);
}

bool latticeCell(int i, int j)
{
    const char *row = shortintro::kLattice[j];
    const char digit = row[63 - i / 4];
    const int value = digit <= '9' ? digit - '0' : digit - 'a' + 10;
    return (value >> (i % 4)) & 1;
}

// One step of kBand running sums at once, a sample of each line: added in,
// taken out, scaled into the result. `__restrict` (the sums, the samples and
// the result never overlap) lets the compiler take them several at a time.
void addTo(float *__restrict sum, const float *__restrict in, int n)
{
    for (int j = 0; j < n; ++j)
        sum[j] += in[j];
}
void takeFrom(float *__restrict sum, const float *__restrict in, int n)
{
    for (int j = 0; j < n; ++j)
        sum[j] -= in[j];
}
void scaleInto(float *__restrict res, const float *__restrict sum, float share, int n)
{
    for (int j = 0; j < n; ++j)
        res[j] = sum[j] * share;
}

// A Gaussian blur of `sigma` as three box blurs, the way the Filter Effects
// specification defines it for a deviation of 2 or more: boxes of d, where
// d = floor(sigma * 3 * sqrt(2 pi) / 4 + 0.5); for an even d, two boxes of d
// (one leaning left, one right) and one of d + 1, centred.
void boxBlur(std::vector<float> &data, std::vector<float> &scratch, int w, int h, double sigma)
{
    const int d = std::max(1, int(std::floor(sigma * 3 * std::sqrt(2 * kPi) / 4 + 0.5)));
    struct Box { int before, after; };
    std::vector<Box> boxes;
    if (d % 2) {
        boxes = {{d / 2, d / 2}, {d / 2, d / 2}, {d / 2, d / 2}};
    } else {
        boxes = {{d / 2, d / 2 - 1}, {d / 2 - 1, d / 2}, {d / 2, d / 2}};
    }
    // Each of a line's three channels is summed along the line as a running
    // sum: the first box.after + 1 samples, then for each sample one more in
    // and one out; outside the picture is black. A sum waits on the step
    // before it, so up to kBand lines are summed side by side, one step of
    // each at a time, and the processor overlaps them. The three boxes run
    // one after the other on such a band while the processor's cache holds
    // it: across, the three channels of a few rows; down, kBand of the
    // samples across. Each sum takes the same steps as it would line by line.
    float sum[kBand];
    const auto run = [&](float *a, float *b, int lanes, int length) {
        // `lanes` lines of `length` samples, side by side: sample i of each
        // line in a[i * kBand + line]. The result ends in `a`, `b` the scratch.
        for (const Box &box : boxes) {
            const float share = 1.0f / float(box.before + box.after + 1);
            std::fill_n(sum, lanes, 0.0f);
            for (int k = 0; k <= box.after && k < length; ++k)
                addTo(sum, a + size_t(k) * kBand, lanes);
            for (int i = 0; i < length; ++i) {
                scaleInto(b + size_t(i) * kBand, sum, share, lanes);
                const int add = i + box.after + 1, drop = i - box.before;
                if (add < length)
                    addTo(sum, a + size_t(add) * kBand, lanes);
                if (drop >= 0)
                    takeFrom(sum, a + size_t(drop) * kBand, lanes);
            }
            std::swap(a, b);
        }
        return a;   // three swaps: the result is in the buffer `b` was
    };
    const size_t row = size_t(w) * 3;
    constexpr int kRows = kBand / 3;
    const size_t half = size_t(std::max(w, h)) * kBand;
    scratch.resize(half * 2);
    float *a = scratch.data(), *b = a + half;
    for (int y0 = 0; y0 < h; y0 += kRows) {   // across: the three channels of kRows rows, side by side
        const int rows = std::min(kRows, h - y0);
        for (int r = 0; r < rows; ++r) {
            const float *in = data.data() + (y0 + r) * row;
            for (int x = 0; x < w; ++x)
                std::copy_n(in + x * 3, 3, a + size_t(x) * kBand + r * 3);
        }
        const float *out = run(a, b, rows * 3, w);
        for (int r = 0; r < rows; ++r) {
            float *res = data.data() + (y0 + r) * row;
            for (int x = 0; x < w; ++x)
                std::copy_n(out + size_t(x) * kBand + r * 3, 3, res + x * 3);
        }
    }
    for (size_t q0 = 0; q0 < row; q0 += kBand) {   // down: kBand of the samples across, side by side
        const int band = int(std::min(size_t(kBand), row - q0));
        for (int y = 0; y < h; ++y)
            std::copy_n(data.data() + y * row + q0, band, a + size_t(y) * kBand);
        const float *out = run(a, b, band, h);
        for (int y = 0; y < h; ++y)
            std::copy_n(out + size_t(y) * kBand, band, data.data() + y * row + q0);
    }
}

#if defined(__ARM_NEON)
// Four pixels screen-blended with their glow (three channels, the glow's
// share already in), in the steps of the one-pixel loop in blendGlow:
// vfmaq_f32 rounds c + glow * (255 - c) once, as the compilers build that
// loop for AArch64 (a multiply and an add in one expression are fused).
uint32x4_t screen4(uint32x4_t base, float32x4_t gr, float32x4_t gg, float32x4_t gb)
{
    const uint32x4_t level = vdupq_n_u32(255);
    const float32x4_t half = vdupq_n_f32(0.5f);
    const auto blend = [&](uint32x4_t c, float32x4_t glow) {   // int(c + glow * (255 - c) + 0.5f), to 8 bits
        const float32x4_t sum = vfmaq_f32(vcvtq_f32_u32(c), glow, vcvtq_f32_u32(vsubq_u32(level, c)));
        return vandq_u32(vreinterpretq_u32_s32(vcvtq_s32_f32(vaddq_f32(sum, half))), level);
    };
    const uint32x4_t r = blend(vandq_u32(vshrq_n_u32(base, 16), level), gr);
    const uint32x4_t g = blend(vandq_u32(vshrq_n_u32(base, 8), level), gg);
    const uint32x4_t b = blend(vandq_u32(base, level), gb);
    return vorrq_u32(vdupq_n_u32(0xff000000u), vorrq_u32(vshlq_n_u32(r, 16), vorrq_u32(vshlq_n_u32(g, 8), b)));
}

// Four glow columns side by side (`g`: theirs and the next one's, three
// channels each), each over four pixels that take the same four shares: the
// steps of blendGlow, the four columns' pixel j at a time.
void blendQuad(QRgb *line, const float *g, const float share[4])
{
    const float32x4x3_t at = vld3q_f32(g), next = vld3q_f32(g + 3);
    const float32x4_t dr = vsubq_f32(next.val[0], at.val[0]), dg = vsubq_f32(next.val[1], at.val[1]),
                      db = vsubq_f32(next.val[2], at.val[2]);
    uint32x4x4_t pixels = vld4q_u32(line);   // val[j]: each column's pixel j
    for (int j = 0; j < 4; ++j)
        pixels.val[j] = screen4(pixels.val[j], vfmaq_n_f32(at.val[0], dr, share[j]), vfmaq_n_f32(at.val[1], dg, share[j]),
                                vfmaq_n_f32(at.val[2], db, share[j]));
    vst4q_u32(line, pixels);
}
#endif

// Screen-blends over `count` pixels a glow that runs from `g0` to `g1`
// (three channels each, the glow's share already in): pixel x takes
// g0 + (g1 - g0) * share[x]. A glow under 1e-4 in every channel leaves a
// pixel as it is (it adds under 0.03 of a level).
void blendGlow(QRgb *line, const float *share, int count, const float *g0, const float *g1)
{
    const float dr = g1[0] - g0[0], dg = g1[1] - g0[1], db = g1[2] - g0[2];
    int x = 0;
#if defined(__ARM_NEON)
    // Four pixels at a time; every pixel is blended, and one whose glow is
    // under 1e-4 comes out as it was.
    const float32x4_t r0 = vdupq_n_f32(g0[0]), gr0 = vdupq_n_f32(g0[1]), b0 = vdupq_n_f32(g0[2]);
    for (; x + 4 <= count; x += 4) {
        const float32x4_t k = vld1q_f32(share + x);
        vst1q_u32(line + x, screen4(vld1q_u32(line + x), vfmaq_n_f32(r0, k, dr), vfmaq_n_f32(gr0, k, dg), vfmaq_n_f32(b0, k, db)));
    }
#endif
    for (; x < count; ++x) {
        const float gr = g0[0] + dr * share[x], gg = g0[1] + dg * share[x], gb = g0[2] + db * share[x];
        if (gr < 1e-4f && gg < 1e-4f && gb < 1e-4f)
            continue;
        const QRgb base = line[x];
        const int r = qRed(base), g = qGreen(base), bl = qBlue(base);
        line[x] = qRgb(int(r + gr * (255 - r) + 0.5f), int(g + gg * (255 - g) + 0.5f), int(bl + gb * (255 - bl) + 0.5f));
    }
}

} // namespace

ShortIntroPicture::ShortIntroPicture(QSize size) : m_size(size)
{
    m_scale = size.height() / kH;
    m_left = (size.width() - kW * m_scale) / 2;
    build();
    m_mark = drawMark();
    int top = size.height(), bottom = -1, left = size.width(), right = -1;
    for (int y = 0; y < m_mark.height(); ++y) {
        const QRgb *line = reinterpret_cast<const QRgb *>(m_mark.constScanLine(y));
        for (int x = 0; x < m_mark.width(); ++x)
            if (qAlpha(line[x])) {
                top = std::min(top, y);
                bottom = std::max(bottom, y);
                left = std::min(left, x);
                right = std::max(right, x);
            }
    }
    m_markBox = bottom < 0 ? QRect() : QRect(QPoint(left, top), QPoint(right, bottom));
    const int W = size.width(), H = size.height(), w4 = std::max(1, W / 4), h4 = std::max(1, H / 4);
    m_smallU.resize(std::max(0, W));
    for (int x = 0; x < W; ++x)
        m_smallU[x] = std::min(w4 - 1, x * w4 / W);
    m_smallV.resize(std::max(0, H));
    for (int y = 0; y < H; ++y)
        m_smallV[y] = std::min(h4 - 1, y * h4 / H);
}

QPointF ShortIntroPicture::ring(const Piece &g, double t) const
{
    const double a = g.a0 + g.w * t + g.pull * ease((t - kSign) / 1.5);
    const double R = g.R * (1 - 0.3 * ease((t - kSign + 0.3) / 1.6));
    return {kW / 2 + std::cos(a) * R, kH / 2 + std::sin(a) * R * kFlat};
}

void ShortIntroPicture::build()
{
    // The pieces: straight-edged slivers of the display, their dots in rows.
    for (int n = 0; n < kPieces; ++n) {
        const double u = hash(n, 3), R = 300 + 760 * std::pow(u, 0.8), size = 4 + 11 * hash(n, 5) * (0.5 + 0.5 * u);
        const int k = 3 + int(std::floor(hash(n, 7) * 3));
        const double base = hash(n, 9) * 7;
        std::vector<QPointF> V;
        for (int i = 0; i < k; ++i) {
            const double a = base + (i + 0.15 + 0.7 * hash(n * 9 + i, 11)) * 2 * kPi / k;
            const double r = size * (0.55 + 0.45 * hash(n * 9 + i, 13));
            V.emplace_back(std::cos(a) * r * (1 + hash(n, 15)), std::sin(a) * r);
        }
        const auto inside = [&](double x, double y) {
            for (int i = 0; i < k; ++i) {
                const QPointF p = V[i], b = V[(i + 1) % k];
                if ((b.x() - p.x()) * (y - p.y()) - (b.y() - p.y()) * (x - p.x()) < 0)
                    return false;
            }
            return true;
        };
        Piece g{R, hash(n, 17) * 2 * kPi, 0.22 + 190 / R, 0.5 + 150 / R, (R - 300) / 760, 0.5 + 0.5 * hash(n, 19),
                (hash(n, 21) - 0.5) * 2.4, 1.2 + 3 * hash(n, 23), hash(n, 25) * kPi, hash(n, 27) * 7, 0};
        g.first = int(m_dots.size());
        for (int j = -30; j <= 30; ++j)
            for (int i = -30; i <= 30; ++i)
                if (inside(i, j))
                    m_dots.push_back({i * kPitch, j * kPitch, hash(i * 3 + n, j * 5 + 2), 0, 0});
        g.count = int(m_dots.size()) - g.first;
        if (g.count == 0)
            continue;
        g.go = kSign + 0.03 + g.ph * 0.5;   // let go for the mark: the near ones first
        m_pieces.push_back(g);
    }
    // The mark's cells, column by column, as places in the design.
    std::vector<QPointF> cells;
    for (int i = 0; i < kGridW; ++i)
        for (int j = 0; j < kGridH; ++j)
            if (latticeCell(i, j))
                cells.emplace_back(kW / 2 + (i + 0.5 - kGridW / 2.0) * kPitch, kH / 2 + (j + 0.5 - kGridH / 2.0) * kPitch);
    m_cells = int(cells.size());
    if (cells.empty())
        return;
    // Places are taken left to right by the pieces as they stand, left to
    // right, when they are let go; none goes out.
    std::vector<int> order(m_pieces.size());
    std::iota(order.begin(), order.end(), 0);
    std::vector<double> standing(m_pieces.size());
    for (size_t p = 0; p < m_pieces.size(); ++p)
        standing[p] = ring(m_pieces[p], m_pieces[p].go + 0.3).x();
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return standing[a] < standing[b]; });
    const double total = double(m_dots.size()), places = double(cells.size());
    double taken = 0;
    for (int p : order) {
        const Piece &g = m_pieces[p];
        const int first = int(std::floor(taken * places / total));
        const int span = std::max(1, int(std::ceil(g.count * places / total)));
        for (int m = 0; m < g.count; ++m) {
            const QPointF &to = cells[std::min(int(cells.size()) - 1, first + m % span)];
            m_dots[g.first + m].tx = to.x();
            m_dots[g.first + m].ty = to.y();
        }
        taken += g.count;
    }
}

QImage ShortIntroPicture::drawMark() const
{
    QImage image(m_size, QImage::Format_ARGB32_Premultiplied);
    image.fill(Qt::transparent);
    QPainter painter(&image);
    painter.setRenderHint(QPainter::Antialiasing);
    painter.setRenderHint(QPainter::TextAntialiasing);
    painter.translate(m_left, 0);
    painter.scale(m_scale, m_scale);
    const double k = kCellsPerMm * kPitch;   // design pixels a millimetre
    QLinearGradient letters(0, kH / 2 - 26, 0, kH / 2 + 72);
    letters.setColorAt(0, QColor(0xFF, 0xFF, 0xFF));
    letters.setColorAt(0.45, QColor(0xF3, 0xEB, 0xDD));
    letters.setColorAt(1, QColor(0x8F, 0x8B, 0x84));
    for (const shortintro::Outline &outline : shortintro::kOutlines) {
        const bool crescent = std::strcmp(outline.name, "crescent") == 0;
        const double push = crescent ? kCrescentShift : 0;
        const int n = outline.count;
        std::vector<QPointF> P;
        for (int i = 0; i < n; ++i)
            P.emplace_back(kW / 2 + (outline.points[i][0] + push - kLogoX) * k, kH / 2 - (outline.points[i][1] - kLogoY) * k);
        const auto mid = [&](int i) { return (P[i % n] + P[(i + 1) % n]) / 2; };
        const auto length = [&](int i) {
            const QPointF d = P[(i + 1) % n] - P[i % n];
            return std::hypot(d.x(), d.y());
        };
        // Short sides are rounded off through their corners; long ones stay straight.
        QPainterPath path;
        path.setFillRule(Qt::WindingFill);
        path.moveTo(mid(0));
        for (int i = 1; i <= n; ++i) {
            if (length(i - 1) < 1.3 * k && length(i) < 1.3 * k) {
                path.quadTo(P[i % n], mid(i));
            } else {
                path.lineTo(P[i % n]);
                path.lineTo(mid(i));
            }
        }
        path.closeSubpath();
        painter.fillPath(path, crescent ? QBrush(QColor(0xFF, 0xE1, 0x4A)) : QBrush(letters));
    }
    // The trademark sign between the N and the crescent.
    QFont font(QStringLiteral("Outfit"));
    font.setPixelSize(22);
    font.setWeight(QFont::Medium);
    painter.setFont(font);
    painter.setPen(QColor(0xF3, 0xEB, 0xDD));
    const double x = kW / 2 + (79.77 - kLogoX) * k + 6, top = kH / 2 - (49.37 - kLogoY) * k - 3;
    painter.drawText(QPointF(x, top + QFontMetricsF(font).ascent()), QStringLiteral("™"));
    return image;
}

void ShortIntroPicture::stamp(double x, double y, double half) const
{
    // A step's dots are filled as one path, and the share of a pixel each
    // dot covers is added up (as the design is drawn: where dots of a
    // step lie on one another, their partly covered edges add up to a whole
    // pixel), up to all of it.
    const int W = m_size.width(), H = m_size.height();
    const double x0 = m_left + (x - half) * m_scale, x1 = m_left + (x + half) * m_scale;
    const double y0 = (y - half) * m_scale, y1 = (y + half) * m_scale;
    const int i0 = std::max(0, int(std::floor(x0))), i1 = std::min(W - 1, int(std::ceil(x1)) - 1);
    const int j0 = std::max(0, int(std::floor(y0))), j1 = std::min(H - 1, int(std::ceil(y1)) - 1);
    for (int j = j0; j <= j1; ++j) {
        const double cy = std::min(y1, j + 1.0) - std::max(y0, double(j));
        for (int i = i0; i <= i1; ++i) {
            const double cx = std::min(x1, i + 1.0) - std::max(x0, double(i));
            const int share = int(std::lround(cx * cy * 256));
            if (share <= 0)
                continue;
            const size_t p = size_t(j) * W + i;
            if (m_cover[p] == 0)
                m_touched.push_back(j << 16 | i);
            m_cover[p] = std::uint16_t(std::min(256, m_cover[p] + share));
        }
    }
}

void ShortIntroPicture::paint(double t, QImage &out) const
{
    const int W = m_size.width(), H = m_size.height();
    if (out.size() != m_size || out.format() != QImage::Format_RGB32)
        out = QImage(m_size, QImage::Format_RGB32);
    if (W <= 0 || H <= 0)
        return;
    if (W > 0xffff || H > 0x7fff) {   // a pixel is kept as its row and column, packed in an int
        out.fill(Qt::black);
        return;
    }
    const size_t N = size_t(W) * H;
    const double real = ramp(t, kSign + 1.55, kSign + 2.15);   // the dots becoming the drawn mark
    const double come = ramp(t, 0, 0.45);                       // out of black
    out.fill(Qt::black);

    // The glow's picture, a quarter of the screen: what is lit, summed.
    const int w4 = std::max(1, W / 4), h4 = std::max(1, H / 4);
    m_small.assign(size_t(w4) * h4 * 3, 0.0f);
    const auto addSmall = [&](int x, int y, int r, int g, int b) {
        float *cell = m_small.data() + (size_t(m_smallV[y]) * w4 + m_smallU[x]) * 3;
        cell[0] += r;
        cell[1] += g;
        cell[2] += b;
    };

    // The dots, in six steps of brightness. Each step is one path laid over
    // the steps before it.
    if (m_through.size() != N)
        m_through.assign(N, 1.0f);
    if (m_cover.size() != N)
        m_cover.assign(N, 0);
    m_lit.clear();
    if (real < 1) {
        std::array<std::vector<QPointF>, kLevels> levels;
        for (const Piece &g : m_pieces) {
            const QPointF at = ring(g, t);
            const double turn = g.spin * t + g.p1, tip = std::cos(g.flip * t + g.p1);
            const double ca = std::cos(g.axis), sa = std::sin(g.axis), ct = std::cos(turn), st = std::sin(turn);
            for (int m = 0; m < g.count; ++m) {
                const Dot &d = m_dots[g.first + m];
                const double along = d.dx * ca + d.dy * sa, across = (d.dy * ca - d.dx * sa) * tip;
                const double lx = along * ca - across * sa, ly = along * sa + across * ca;
                const double h = ease((t - g.go - d.ph * 0.08) / 0.6);
                const double x = mix(at.x() + lx * ct - ly * st, d.tx, h), y = mix(at.y() + lx * st + ly * ct, d.ty, h);
                const double v = mix(g.v * (0.4 + 0.6 * std::abs(tip)) * come, 1, h);   // edge-on, a piece dims
                if (v < 0.03 || x < -9 || x > kW + 9 || y < -9 || y > kH + 9)
                    continue;
                levels[std::min(kLevels - 1, int(std::floor(v * kLevels)))].emplace_back(x, y);
            }
        }
        for (int l = 0; l < kLevels; ++l) {
            if (levels[l].empty())
                continue;
            const float alpha = float(std::pow((l + 1.0) / kLevels, 1.45) * (1 - real));
            m_touched.clear();
            for (const QPointF &p : levels[l])
                stamp(p.x(), p.y(), kDotHalf);
            for (int at : m_touched) {
                const size_t p = size_t(at >> 16) * W + (at & 0xffff);
                if (m_through[p] == 1.0f)
                    m_lit.push_back(at);
                m_through[p] *= 1.0f - alpha * m_cover[p] / 256.0f;
                m_cover[p] = 0;
            }
        }
    }
    // The lit pixels, each into the frame and into the glow's picture (black
    // adds nothing) as it is written, but for those the drawn mark is laid
    // over below: the mark's bounds are summed from the frame after it. A
    // pixel is in m_lit twice only if a step left it exactly unlit (1 - real
    // under 1e-4, every step's alpha that small), and then it is black at
    // both visits, as the finished frame has it.
    QRgb *pixels = reinterpret_cast<QRgb *>(out.bits());
    const int stride = out.bytesPerLine() / 4;
    for (int at : m_lit) {
        const int x = at & 0xffff, y = at >> 16;
        const size_t p = size_t(y) * W + x;
        const float lit = 1.0f - m_through[p];
        m_through[p] = 1.0f;
        const int r = int(float(kYellow[0]) * lit + 0.5f), g = int(float(kYellow[1]) * lit + 0.5f), b = int(float(kYellow[2]) * lit + 0.5f);
        pixels[size_t(y) * stride + x] = qRgb(r, g, b);
        if (!(real > 0 && m_markBox.contains(x, y)))
            addSmall(x, y, r, g, b);
    }

    // The drawn mark over the dots as it comes, within its own bounds.
    if (real > 0) {
        const float share = float(real);
        for (int y = m_markBox.top(); y <= m_markBox.bottom(); ++y) {
            QRgb *line = pixels + size_t(y) * stride;
            const QRgb *mark = reinterpret_cast<const QRgb *>(m_mark.constScanLine(y));
            for (int x = m_markBox.left(); x <= m_markBox.right(); ++x) {
                const QRgb m = mark[x];
                if (qAlpha(m) == 0)
                    continue;
                const QRgb below = line[x];
                const float keep = 1.0f - share * qAlpha(m) / 255.0f;
                line[x] = qRgb(int(qRed(m) * share + qRed(below) * keep + 0.5f), int(qGreen(m) * share + qGreen(below) * keep + 0.5f),
                               int(qBlue(m) * share + qBlue(below) * keep + 0.5f));
            }
        }
    }
    // The mark's bounds, into the glow's picture as the frame has them now.
    if (real > 0)
        for (int y = m_markBox.top(); y <= m_markBox.bottom(); ++y)
            for (int x = m_markBox.left(); x <= m_markBox.right(); ++x) {
                const QRgb c = pixels[size_t(y) * stride + x];
                if (c != qRgb(0, 0, 0))
                    addSmall(x, y, qRed(c), qGreen(c), qBlue(c));
            }
    const float area = float(W) * H / (float(w4) * h4) * 255.0f;
    for (float &v : m_small)
        v /= area;

    glowOver(pixels, stride);
}

// The glow (m_small, the lit picture summed at a quarter of the size)
// blurred, and screen-blended at one half over the frame.
void ShortIntroPicture::glowOver(QRgb *pixels, int stride) const
{
    const int W = m_size.width(), H = m_size.height();
    const int w4 = std::max(1, W / 4), h4 = std::max(1, H / 4);
    boxBlur(m_small, m_blur, w4, h4, kGlowSigma * m_scale / 4);
    const double fx = double(W) / w4, fy = double(H) / h4;
    std::vector<float> row(size_t(w4) * 3);
    std::vector<float> rowMax(h4, 0.0f);   // the largest of each glow row, or 0 (a maximum is the same in any order)
    for (int v = 0; v < h4; ++v) {
        const float *in = m_small.data() + size_t(v) * w4 * 3;
        float most = 0;
        int k = 0;
#if defined(__ARM_NEON)
        float32x4_t most4 = vdupq_n_f32(0);
        for (; k + 4 <= w4 * 3; k += 4)
            most4 = vmaxq_f32(most4, vld1q_f32(in + k));
        most = vmaxvq_f32(most4);
#endif
        for (; k < w4 * 3; ++k)
            most = std::max(most, in[k]);
        rowMax[v] = most;
    }
    if (m_across.size() != size_t(W)) {
        m_across.resize(W);
        m_spans.assign(size_t(w4) + 1, W);
        for (int x = 0, u = 0; x < W; ++x) {   // a screen column's left glow column never falls going right
            const double su = std::min(std::max((x + 0.5) / fx - 0.5, 0.0), w4 - 1.0);
            const int u0 = int(su);
            m_across[x] = float(su - u0);
            for (; u <= u0; ++u)
                m_spans[u] = x;
        }
    }
    const float faint = 0.5f / 255.0f / float(kGlowShare);
    // Where the glow is under 0.4 of a level in every channel, the blend
    // adds less than 0.4 of a level, which rounds away: the pixel keeps its
    // colour. A pixel's glow lies between that of its two columns in `row`,
    // so the screen's columns between two such quiet glow columns are passed
    // over, as the faint rows are.
    const float quiet = 0.4f / 255.0f;
    std::vector<char> shows(size_t(w4), 0);
    // The glow columns, from quadFrom to quadTo, over four pixels each that
    // take the same four shares (on a screen four times the glow's width,
    // all but the first and last), are blended four columns at a time; the
    // columns quadTo and after it are not, so a column's next is never the
    // last one's clamped stand-in.
    int quadFrom = 0, quadTo = 0;
    float quad[4] = {};
#if defined(__ARM_NEON)
    const auto fourWide = [&](int u) { return m_spans[u + 1] - m_spans[u] == 4; };
    while (quadFrom < w4 && !fourWide(quadFrom))
        ++quadFrom;
    if (quadFrom < w4) {
        std::copy_n(m_across.data() + m_spans[quadFrom], 4, quad);
        quadTo = quadFrom;
        while (quadTo < w4 - 1 && fourWide(quadTo) && std::equal(quad, quad + 4, m_across.data() + m_spans[quadTo]))
            ++quadTo;
    }
#endif
    for (int y = 0; y < H; ++y) {
        const double sv = std::min(std::max((y + 0.5) / fy - 0.5, 0.0), h4 - 1.0);
        const int v0 = int(sv), v1 = std::min(h4 - 1, v0 + 1);
        if (rowMax[v0] < faint && rowMax[v1] < faint)
            continue;
        const float wv = float(sv - v0);
        const float *a = m_small.data() + size_t(v0) * w4 * 3, *b = m_small.data() + size_t(v1) * w4 * 3;
        for (int k = 0; k < w4 * 3; ++k)
            row[k] = (a[k] * (1 - wv) + b[k] * wv) * float(kGlowShare);
        for (int u = 0; u < w4; ++u) {
            const float *g = row.data() + u * 3;
            shows[u] = g[0] >= quiet || g[1] >= quiet || g[2] >= quiet;
        }
        QRgb *line = pixels + size_t(y) * stride;
        for (int u = 0; u < w4;) {
#if defined(__ARM_NEON)
            // Only NEON has blendQuad; without it quadTo stays 0 and every
            // column takes blendGlow below.
            if (u >= quadFrom && u + 4 <= quadTo) {
                if (std::any_of(shows.begin() + u, shows.begin() + u + 5, [](char c) { return c; }))
                    blendQuad(line + m_spans[u], row.data() + u * 3, quad);
                u += 4;
                continue;
            }
#endif
            const int u1 = std::min(w4 - 1, u + 1), x0 = m_spans[u];
            if (shows[u] || shows[u1])
                blendGlow(line + x0, m_across.data() + x0, m_spans[u + 1] - x0, row.data() + u * 3, row.data() + u1 * 3);
            ++u;
        }
    }}
