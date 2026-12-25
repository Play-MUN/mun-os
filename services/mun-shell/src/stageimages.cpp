#include "stageimages.h"

#include "pngchunks.h"

#include <QBuffer>
#include <QFile>
#include <QImageReader>
#include <QLinearGradient>
#include <QMutexLocker>
#include <QPainterPath>
#include <QRadialGradient>
#include <QUrl>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainter>
#include <QColor>
#include <QtMath>

#include <array>
#include <cmath>
#include <initializer_list>
#include <iterator>
#include <utility>
#include <vector>

namespace {

const QString kDir = QStringLiteral(":/qt/qml/MUN/Shell/images/stage/");
// The design's screen; another size scales it. A picture is drawn as wide as
// this screen, whatever width it was made at (designHeight).
constexpr int kWidth = 1920;
constexpr int kHeight = 1080;
// The design's night colour (qml/stage/Tokens.qml).
constexpr QRgb kNight = 0xff0b1420;

// The horizon's glow: the light it adds at each strength. The glow's own
// colour where it is strongest, along the ridge; around it the same light a
// little warmer and darker, fading out as a haze without turning crimson.
// Each stop is the colour's hue turned towards red by so many degrees, with
// a saturation and a value; a game's colour gives its own glow the same way,
// barely turned, so that a cool colour stays itself.
struct GlowStop { double at, turn, saturation, value; };
constexpr GlowStop kGlowStops[] = {
    {0.00, -16, 0.80, 0.00}, {0.15, -15, 0.80, 0.12}, {0.35, -12, 0.84, 0.28},
    {0.60, -8, 0.90, 0.55}, {0.85, -4, 0.97, 0.88}, {1.00, 0, 1.00, 1.00},
};
// The picture's faint upper part reaches far above the ridge; this keeps
// the band under a hundred pixels tall. Its strength is the picture's alpha
// (0..1) to this power.
constexpr double kGlowCurve = 2.4;
// The glow is a soft haze along the ridge, not a fire: the covers and the
// arc in front of it, not the horizon, take the eye. At every column the
// light just above the far ground's ridge stays as the picture has it, and
// the picture is pressed towards the ridge to kGlowHeight of its height; its
// strength is scaled to kGlowStrength, which stops short of the glow's own
// colour, so the ridge carries no bright rim, and at the middle of the
// screen, where the picture is faint, it all but goes out. Without a far
// ground to follow, the picture is pressed towards its own brightest rows,
// kGlowCore of its height down.
constexpr double kGlowCore = 0.68;
constexpr double kGlowHeight = 0.6;
constexpr double kGlowStrength = 0.78;

// The night sky in navy: the picture's clouds kept as faint relief over a
// ramp from a deep navy at the top to a lighter one at the horizon, so that
// no warm colour of the picture stays behind the text and the plates.
constexpr QRgb kSkyTop = 0xff0a1630;
constexpr QRgb kSkyLow = 0xff16305c;
constexpr double kCloudRelief = 0.22;  // how far the picture's light and shade move the navy, either way

// The cover behind Home for a game without a world of its own: where it is
// painted, a little beyond the screen and down to the ground, and the part of
// that size at which it is blurred.
constexpr QRect kRoomOver(-120, -40, 2160, 976);
constexpr int kRoomScale = 8;
constexpr QSize kRoomPart(kRoomOver.width() / kRoomScale, kRoomOver.height() / kRoomScale);

struct Light { float r, g, b; };

// The sky already drawn in `image` (the whole of it), mapped to the navy
// ramp: each pixel keeps how much lighter or darker than the picture's mean
// it is, within the picture's own range, and nothing of its colour.
void navy(QImage &image)
{
    const auto luma = [](QRgb p) { return 0.2126 * qRed(p) + 0.7152 * qGreen(p) + 0.0722 * qBlue(p); };
    double low = 255, high = 0, sum = 0;
    long count = 0;
    for (int y = 0; y < image.height(); y += 4) {
        const QRgb *line = reinterpret_cast<const QRgb *>(image.constScanLine(y));
        for (int x = 0; x < image.width(); x += 4) {
            const double l = luma(line[x]);
            low = qMin(low, l);
            high = qMax(high, l);
            sum += l;
            ++count;
        }
    }
    if (count == 0 || high <= low)
        return;
    const double mean = sum / count, range = high - low;
    const int h = image.height();
    for (int y = 0; y < h; ++y) {
        const double t = std::pow(h > 1 ? y / double(h - 1) : 0.0, 1.4);
        const double r = qRed(kSkyTop) + (qRed(kSkyLow) - qRed(kSkyTop)) * t;
        const double g = qGreen(kSkyTop) + (qGreen(kSkyLow) - qGreen(kSkyTop)) * t;
        const double b = qBlue(kSkyTop) + (qBlue(kSkyLow) - qBlue(kSkyTop)) * t;
        QRgb *line = reinterpret_cast<QRgb *>(image.scanLine(y));
        for (int x = 0; x < image.width(); ++x) {
            // A dark ramp has few steps in eight bits a channel: an ordered
            // dither keeps them from showing as bands, as the glow's does.
            static constexpr int kBayer[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};
            const double d = (kBayer[y & 3][x & 3] + 0.5) / 16.0;
            const double k = 1.0 + 2.0 * kCloudRelief * (luma(line[x]) - mean) / range;
            const auto channel = [&](double v) { return qBound(0, int(std::floor(v * k + d)), 255); };
            line[x] = qRgb(channel(r), channel(g), channel(b));
        }
    }
}

// The light added at `strength` (0..1), 0..255 a channel, for a glow of
// `colour` (HSV).
Light glowLight(const QColor &colour, double strength)
{
    int k = 1;
    while (k < int(std::size(kGlowStops)) - 1 && strength > kGlowStops[k].at)
        ++k;
    const GlowStop &a = kGlowStops[k - 1], &b = kGlowStops[k];
    const double t = qBound(0.0, (strength - a.at) / (b.at - a.at), 1.0);
    const double hue = colour.hsvHueF() < 0 ? 0 : colour.hsvHueF() * 360.0;
    const double turned = std::fmod(hue + a.turn + (b.turn - a.turn) * t + 360.0, 360.0);
    const QColor light = QColor::fromHsvF(turned / 360.0,
                                          qMin(1.0, colour.hsvSaturationF() * (a.saturation + (b.saturation - a.saturation) * t)),
                                          colour.valueF() * (a.value + (b.value - a.value) * t));
    return {float(light.redF() * 255), float(light.greenF() * 255), float(light.blueF() * 255)};
}

// A layer's height on the design's screen: its own height scaled as its
// width is to the screen's, so that the art may come at any size.
int designHeight(const QImage &layer)
{
    return layer.width() > 0 ? qRound(layer.height() * double(kWidth) / layer.width()) : 0;
}

// Where a ground layer, drawn as backdrop() draws it (as wide as the
// screen, standing on its bottom edge sunk by `drop` design pixels), meets
// the sky: at each column of a screen of `size`, the height in its pixels
// at which the layer's alpha crosses one half, with fractions, between the
// layer's columns and rows. Empty when the layer has no such edge in some
// column (or is missing).
std::vector<float> ridge(const QImage &layer, const QSize &size, int drop)
{
    if (layer.isNull() || size.isEmpty())
        return {};
    const QImage alpha = layer.convertToFormat(QImage::Format_Alpha8);
    const int lw = alpha.width(), lh = alpha.height();
    std::vector<float> edge(size_t(lw), -1);
    for (int c = 0; c < lw; ++c) {
        for (int r = 0; r < lh; ++r) {
            const int a = alpha.constScanLine(r)[c];
            if (a >= 128) {
                const int above = r > 0 ? alpha.constScanLine(r - 1)[c] : 0;
                edge[size_t(c)] = r - (a > above ? float(a - 128) / float(a - above) : 0.0f);
                break;
            }
        }
        if (edge[size_t(c)] < 0)
            return {};
    }
    const double sy = size.height() / double(kHeight);
    const double top = (kHeight - designHeight(layer) + drop) * sy, scale = designHeight(layer) * sy / lh;
    std::vector<float> out(size_t(size.width()));
    for (int x = 0; x < size.width(); ++x) {
        const double c = qBound(0.0, (x + 0.5) * lw / size.width() - 0.5, lw - 1.0);
        const int c0 = int(c), c1 = qMin(lw - 1, c0 + 1);
        const double e = edge[size_t(c0)] + (edge[size_t(c1)] - edge[size_t(c0)]) * (c - c0);
        out[size_t(x)] = float(top + e * scale);
    }
    return out;
}

bool colourOf(const QString &text, QRgb *colour)
{
    bool ok = false;
    const uint value = text.toUInt(&ok, 16);
    if (!ok || text.size() != 6)
        return false;
    *colour = 0xff000000u | value;
    return true;
}

} // namespace

StageImages::StageImages() : QQuickImageProvider(QQuickImageProvider::Image)
{
    m_atlas = QImage(kDir + QStringLiteral("icons.png")).convertToFormat(QImage::Format_Grayscale8);
    QFile index(kDir + QStringLiteral("icons.json"));
    if (m_atlas.isNull() || !index.open(QIODevice::ReadOnly)) {
        qWarning("mun-shell: the icon atlas is missing");
        return;
    }
    const QJsonObject icons = QJsonDocument::fromJson(index.readAll()).object();
    for (auto it = icons.begin(); it != icons.end(); ++it) {
        const QJsonObject at = it.value().toObject();
        const QRect rect(at.value(QLatin1String("x")).toInt(), at.value(QLatin1String("y")).toInt(),
                         at.value(QLatin1String("w")).toInt(), at.value(QLatin1String("h")).toInt());
        if (rect.isValid() && m_atlas.rect().contains(rect))
            m_icons.insert(it.key(), rect);
    }
}

QImage StageImages::requestImage(const QString &id, QSize *size, const QSize &requestedSize)
{
    const QStringList parts = id.split(QLatin1Char('/'));
    QImage image;
    QRgb colour = 0;
    if (parts.size() == 2 && parts[0] == QLatin1String("backdrop") && colourOf(parts[1], &colour)) {
        image = backdrop(colour, requestedSize, false);
    } else if (parts.size() == 2 && parts[0] == QLatin1String("ground") && colourOf(parts[1], &colour)) {
        image = backdrop(colour, requestedSize, true);
    } else if (parts.size() == 3 && parts[0] == QLatin1String("icon") && colourOf(parts[2], &colour)) {
        image = icon(parts[1], colour, requestedSize);
    } else if (parts[0] == QLatin1String("cover")) {
        image = tile(cover(id, requestedSize), requestedSize);
    } else if (parts.size() >= 4 && parts[0] == QLatin1String("room") && colourOf(parts[1], &colour)) {
        image = room(colour, cover(id.section(QLatin1Char('/'), 2), kRoomPart), requestedSize);
    } else if (parts.size() == 2 && parts[0] == QLatin1String("moon")) {
        bool ok = false;
        const int thousandths = parts[1].toInt(&ok);
        if (ok && thousandths >= 0 && thousandths <= 1000)
            image = moon(thousandths / 1000.0, requestedSize);
    } else if (parts.size() == 3 && parts[0] == QLatin1String("universe")) {
        image = universe(parts[1], qMax(0, parts[2].toInt()), requestedSize);
    } else if (parts.size() == 2 && parts[0] == QLatin1String("scene")) {
        image = scene(parts[1], requestedSize);
    } else if (parts.size() == 3 && parts[0] == QLatin1String("tint") && colourOf(parts[1], &colour)) {
        image = tint(colour, qBound(0, parts[2].toInt(), 1000) / 1000.0, requestedSize);
    } else if (parts.size() == 3 && parts[0] == QLatin1String("shadow")) {
        image = shadow(qMax(0, parts[1].toInt()), qMax(0, parts[2].toInt()), requestedSize);
    }
    if (size)
        *size = image.size();
    return image;
}

QImage StageImages::tinted(const QImage &coverage, QRgb colour)
{
    QImage out(coverage.size(), QImage::Format_ARGB32_Premultiplied);
    const int r = qRed(colour), g = qGreen(colour), b = qBlue(colour);
    for (int y = 0; y < coverage.height(); ++y) {
        const uchar *in = coverage.constScanLine(y);
        QRgb *line = reinterpret_cast<QRgb *>(out.scanLine(y));
        for (int x = 0; x < coverage.width(); ++x) {
            const int a = in[x];
            line[x] = qRgba(r * a / 255, g * a / 255, b * a / 255, a);
        }
    }
    return out;
}

QList<QRgb> StageImages::glowRamp(QRgb glow)
{
    const QColor colour = QColor::fromRgb(glow).toHsv();
    QList<QRgb> ramp(256);
    for (int i = 0; i < 256; ++i) {
        const Light l = glowLight(colour, std::pow(i / 255.0, kGlowCurve));
        const int r = qRound(l.r), g = qRound(l.g), b = qRound(l.b);
        // Added light: its own brightness is how much there is of it.
        ramp[i] = qRgba(r, g, b, qMax(r, qMax(g, b)));
    }
    return ramp;
}

bool StageImages::moonLit(double x, double y, double phase)
{
    const double half = std::sqrt(qMax(0.0, 1.0 - y * y));
    const double terminator = half * std::cos(2.0 * M_PI * phase);
    return phase <= 0.5 ? x > terminator : x < -terminator;
}

std::vector<float> StageImages::smoothed(const QImage &alpha, double sigma)
{
    // A Gaussian of `sigma` pixels, across then down; the edges held.
    const int w = alpha.width(), h = alpha.height(), radius = int(std::ceil(sigma * 3));
    std::vector<float> kernel(2 * radius + 1);
    float total = 0;
    for (int i = -radius; i <= radius; ++i)
        total += kernel[i + radius] = float(std::exp(-i * i / (2 * sigma * sigma)));
    for (float &k : kernel)
        k /= total;
    std::vector<float> across(size_t(w) * h), out(size_t(w) * h);
    for (int y = 0; y < h; ++y) {
        const uchar *in = alpha.constScanLine(y);
        for (int x = 0; x < w; ++x) {
            float sum = 0;
            for (int i = -radius; i <= radius; ++i)
                sum += kernel[i + radius] * in[qBound(0, x + i, w - 1)];
            across[size_t(y) * w + x] = sum;
        }
    }
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x) {
            float sum = 0;
            for (int i = -radius; i <= radius; ++i)
                sum += kernel[i + radius] * across[size_t(qBound(0, y + i, h - 1)) * w + x];
            out[size_t(y) * w + x] = sum;
        }
    return out;
}

void StageImages::addGlow(QImage &out, const std::vector<float> &mask, const QSize &maskSize, const QColor &colour,
                          const QRect &where, const std::vector<float> &anchor, double press, double strength)
{
    // `mask` is the glow picture's alpha (0..255, with fractions) at its
    // own size, `maskSize`, which is stretched over `where`; then, at each
    // column x of `out`, pressed vertically towards the line y = anchor[x]
    // (in `out`'s pixels) to `press` of its height. The light is looked up in
    // a table of 16 steps for each of the alpha's (linear between them),
    // then added to each pixel, the fraction left decided by a 4 x 4
    // ordered dither; the pixel's alpha (over a game's world) takes the
    // light's brightness, as the light is premultiplied.
    const int mw = maskSize.width(), mh = maskSize.height();
    if (mw <= 0 || mh <= 0 || where.isEmpty() || mask.size() != size_t(mw) * mh || press <= 0
        || anchor.size() != size_t(out.width()))
        return;
    constexpr int kSteps = 16;
    std::vector<Light> table(255 * kSteps + 2);
    for (size_t i = 0; i < table.size(); ++i)
        table[i] = glowLight(colour, strength * std::pow(qMin(1.0, double(i) / (255 * kSteps)), kGlowCurve));
    static constexpr float kDither[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};
    const bool alpha = out.hasAlphaChannel();
    const int y0 = qMax(0, where.top()), y1 = qMin(out.height(), where.top() + where.height());
    const int x1 = qMin(out.width(), where.left() + where.width());
    for (int y = y0; y < y1; ++y) {
        QRgb *line = reinterpret_cast<QRgb *>(out.scanLine(y));
        for (int x = qMax(0, where.left()); x < x1; ++x) {
            const double u = qBound(0.0, (x - where.left() + 0.5) * mw / where.width() - 0.5, mw - 1.0);
            const int u0 = int(u), u1 = qMin(mw - 1, u0 + 1);
            const float fu = float(u - u0);
            const double unpressed = anchor[size_t(x)] + (y + 0.5 - anchor[size_t(x)]) / press;
            const double v = qBound(0.0, (unpressed - where.top()) * mh / where.height() - 0.5, mh - 1.0);
            const int v0 = int(v), v1 = qMin(mh - 1, v0 + 1);
            const float fv = float(v - v0);
            const float m = (mask[size_t(v0) * mw + u0] * (1 - fu) + mask[size_t(v0) * mw + u1] * fu) * (1 - fv)
                            + (mask[size_t(v1) * mw + u0] * (1 - fu) + mask[size_t(v1) * mw + u1] * fu) * fv;
            const float at = qBound(0.0f, m, 255.0f) * kSteps;
            const int i = int(at);
            const float f = at - i;
            const Light &a = table[i], &b = table[i + 1];
            const float lr = a.r + (b.r - a.r) * f, lg = a.g + (b.g - a.g) * f, lb = a.b + (b.b - a.b) * f;
            if (lr < 0.002f && lg < 0.002f && lb < 0.002f)
                continue;
            const float d = (kDither[y & 3][x & 3] + 0.5f) / 16.0f;
            const auto add = [d](int base, float light) { return qMin(255, int(base + light + d)); };
            const QRgb p = line[x];
            line[x] = qRgba(add(qRed(p), lr), add(qGreen(p), lg), add(qBlue(p), lb),
                            alpha ? add(qAlpha(p), qMax(lr, qMax(lg, lb))) : 255);
        }
    }
}

QImage StageImages::backdrop(QRgb glow, const QSize &requestedSize, bool overWorld) const
{
    const QSize size = requestedSize.isValid() ? requestedSize : QSize(kWidth, kHeight);
    QImage out(size, overWorld ? QImage::Format_ARGB32_Premultiplied : QImage::Format_RGB32);
    out.fill(overWorld ? Qt::transparent : Qt::black);
    QPainter painter(&out);
    painter.setRenderHint(QPainter::SmoothPixmapTransform);
    painter.scale(size.width() / double(kWidth), size.height() / double(kHeight));
    // Every layer but the sky stands on the bottom edge, sunk a little
    // below it: the pictures' ridge is higher than the design's, which
    // leaves the games' second row clear of the horizon's light.
    constexpr int kGroundDrop = 40;
    const auto ground = [&](const QImage &layer) {
        if (!layer.isNull())
            painter.drawImage(QRect(0, kHeight - designHeight(layer) + kGroundDrop, kWidth, designHeight(layer)), layer);
    };
    const QImage sky = overWorld ? QImage() : QImage(kDir + QStringLiteral("sky.png"));
    if (overWorld) {
        // Over a game's world there is no sky of the stage's: the world
        // shows through, darkening into the night above the horizon, where
        // the arc and the hints are read, and a little under the top bar.
        const QColor night(kNight);
        const auto shade = [&](int from, int to, qreal first, qreal last) {
            QLinearGradient ramp(0, from, 0, to);
            ramp.setColorAt(0, QColor(night.red(), night.green(), night.blue(), qRound(first * 255)));
            ramp.setColorAt(1, QColor(night.red(), night.green(), night.blue(), qRound(last * 255)));
            painter.fillRect(QRect(0, from, kWidth, to - from), ramp);
        };
        shade(0, 150, 0.6, 0);
        shade(660, 850, 0, 1);
        painter.fillRect(QRect(0, 850, kWidth, kHeight - 850), night);
    }
    if (!sky.isNull()) {
        painter.drawImage(QRect(0, 0, kWidth, kHeight), sky);
        painter.end();
        navy(out);
        painter.begin(&out);
        painter.setRenderHint(QPainter::SmoothPixmapTransform);
        painter.scale(size.width() / double(kWidth), size.height() / double(kHeight));
    }
    // The glow is light added to the sky behind it, as much as its alpha
    // says (its grey repeats the alpha and is not used). It is a thin band
    // along the far ground's ridge, so the picture stands a little above
    // the bottom edge and its faint upper part is pressed down (kGlowCurve).
    //
    // Along the ridge one step of the picture's 8-bit alpha is as many as
    // eight of the light's: drawn as it comes, its steps, and the trace of a
    // picture enlarged to its size, show as blocks. So its alpha is smoothed
    // first, by 1.5 of its pixels (finer than anything drawn in it), the
    // light is worked out with fractions at every pixel of the screen, and
    // it is added to the sky with an ordered dither, so that no band shows.
    const QImage far(kDir + QStringLiteral("horizon-far.png"));
    const QImage mask = QImage(kDir + QStringLiteral("horizon-glow.png")).convertToFormat(QImage::Format_Alpha8);
    if (!mask.isNull()) {
        constexpr int kGlowRise = 60;
        painter.end();
        const double sx = size.width() / double(kWidth), sy = size.height() / double(kHeight);
        const double full = designHeight(mask);
        const double top = (kHeight - full - kGlowRise + kGroundDrop) * sy;
        std::vector<float> anchor = ridge(far, size, kGroundDrop);
        if (anchor.empty())
            anchor.assign(size_t(size.width()), float(top + full * kGlowCore * sy));
        addGlow(out, smoothed(mask, 1.5), mask.size(), QColor::fromRgb(glow).toHsv(),
                QRect(0, qRound(top), size.width(), qRound(full * sy)), anchor, kGlowHeight, kGlowStrength);
        painter.begin(&out);
        painter.setRenderHint(QPainter::SmoothPixmapTransform);
        painter.scale(sx, sy);
    }
    ground(far);
    ground(QImage(kDir + QStringLiteral("horizon-near.png")));
    return out;
}

QImage StageImages::icon(const QString &name, QRgb colour, const QSize &requestedSize) const
{
    const auto at = m_icons.constFind(name);
    if (at == m_icons.constEnd())
        return {};
    QImage coverage = m_atlas.copy(*at);
    // The height asked for decides; the width follows the icon's shape.
    if (requestedSize.height() > 0 && requestedSize.height() != coverage.height())
        coverage = coverage.scaledToHeight(requestedSize.height(), Qt::SmoothTransformation)
                       .convertToFormat(QImage::Format_Grayscale8);
    return tinted(coverage, colour);
}

void StageImages::setCardCover(const QByteArray &encoded)
{
    QMutexLocker lock(&m_cardCoverLock);
    m_cardCover = encoded;
}

QImage StageImages::cover(const QString &id, const QSize &want)
{
    static const QString kFile = QStringLiteral("cover/file/");
    if (id.startsWith(kFile)) {
        // The path is one percent-encoded segment: its own slashes are not the id's.
        QFile file(QUrl::fromPercentEncoding(id.mid(kFile.size()).toUtf8()));
        return file.open(QIODevice::ReadOnly) ? decoded(&file, want) : QImage();
    }
    if (!id.startsWith(QLatin1String("cover/card/")))
        return {};
    QByteArray encoded;
    {
        QMutexLocker lock(&m_cardCoverLock);
        encoded = m_cardCover;
    }
    QBuffer device(&encoded);
    return !encoded.isEmpty() && device.open(QIODevice::ReadOnly) ? decoded(&device, want) : QImage();
}

QImage StageImages::decoded(QIODevice *device, const QSize &want)
{
    // A cover comes from a game's medium: examined before any decoder sees
    // it, then read as PNG and nothing else, within a cover's sides.
    if (!pngchunks::withinBounds(*device))
        return {};
    QImageReader reader(device, "png");
    const QSize full = reader.size();
    if (!full.isValid() || full.width() > kCoverMaxSide || full.height() > kCoverMaxSide)
        return {};
    // Decoded at the size that fills the tile, never at its own: a grid of
    // large covers holds thumbnails.
    if (!want.isEmpty())
        reader.setScaledSize(full.scaled(want, Qt::KeepAspectRatioByExpanding));
    return reader.read();
}

QImage StageImages::tile(const QImage &picture, const QSize &requestedSize)
{
    if (picture.isNull())
        return {};
    const QSize want = requestedSize.isEmpty() ? picture.size() : requestedSize;
    QImage out(want, QImage::Format_ARGB32_Premultiplied);
    out.fill(Qt::transparent);
    QPainter painter(&out);
    painter.setRenderHint(QPainter::Antialiasing);
    QPainterPath shape;
    const qreal radius = want.height() * 14.0 / 258.0;
    shape.addRoundedRect(QRectF(QPointF(0, 0), QSizeF(want)), radius, radius);
    painter.setClipPath(shape);
    painter.drawImage(QPoint((want.width() - picture.width()) / 2, (want.height() - picture.height()) / 2), picture);
    return out;
}

QImage StageImages::room(QRgb glow, const QImage &picture, const QSize &requestedSize) const
{
    // The cover, a little larger than the screen down to the ground, blurred
    // by 46 of the design's pixels: worked out at an eighth of its size,
    // where that is as smooth, and enlarged with fractions and an ordered
    // dither, so that so slow a change shows no bands.
    constexpr double kBlur = 46.0 / kRoomScale, kBright = 0.5, kSaturation = 1.1;
    const QSize small = kRoomPart;
    if (picture.isNull())
        return {};
    const QSize size = requestedSize.isEmpty() ? QSize(kWidth, kHeight) : requestedSize;
    std::vector<float> channel[3];
    {
        QImage filled(small, QImage::Format_RGB32);
        filled.fill(QColor(kNight));
        QPainter painter(&filled);
        painter.drawImage(QPoint((small.width() - picture.width()) / 2, (small.height() - picture.height()) / 2), picture);
        painter.end();
        for (int c = 0; c < 3; ++c) {
            QImage one(small, QImage::Format_Grayscale8);
            for (int y = 0; y < small.height(); ++y) {
                const QRgb *in = reinterpret_cast<const QRgb *>(filled.constScanLine(y));
                uchar *line = one.scanLine(y);
                for (int x = 0; x < small.width(); ++x)
                    line[x] = uchar(in[x] >> (16 - 8 * c));
            }
            channel[c] = smoothed(one, kBlur);
        }
    }
    QImage out(size, QImage::Format_RGB32);
    const double sx = double(kWidth) / size.width(), sy = double(kHeight) / size.height();
    for (int y = 0; y < size.height(); ++y) {
        const double v = qBound(0.0, ((y + 0.5) * sy - kRoomOver.y()) / kRoomScale - 0.5, small.height() - 1.001);
        const int row = int(v);
        const float down = float(v - row);
        QRgb *line = reinterpret_cast<QRgb *>(out.scanLine(y));
        for (int x = 0; x < size.width(); ++x) {
            static constexpr int kBayer[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};
            const double u = qBound(0.0, ((x + 0.5) * sx - kRoomOver.x()) / kRoomScale - 0.5, small.width() - 1.001);
            const int column = int(u);
            const float across = float(u - column);
            double rgb[3];
            for (int c = 0; c < 3; ++c) {
                const float *at = channel[c].data() + size_t(row) * small.width() + column, *under = at + small.width();
                rgb[c] = (at[0] * (1 - across) + at[1] * across) * (1 - down) + (under[0] * (1 - across) + under[1] * across) * down;
            }
            const double grey = 0.213 * rgb[0] + 0.715 * rgb[1] + 0.072 * rgb[2];
            const double dither = (kBayer[y & 3][x & 3] + 0.5) / 16.0;
            const auto level = [&](double value) {
                return qBound(0, int(std::floor((grey + (value - grey) * kSaturation) * kBright + dither)), 255);
            };
            line[x] = qRgb(level(rgb[0]), level(rgb[1]), level(rgb[2]));
        }
    }
    // The words are read at the left; the grounds and their light over it.
    QPainter painter(&out);
    QColor night(kNight);
    QLinearGradient shade(0, 0, size.width(), 0);
    for (const auto &[at, strength] : {std::pair{0.0, 0.88}, std::pair{0.26, 0.69}, std::pair{0.52, 0.0}}) {
        night.setAlphaF(float(strength));
        shade.setColorAt(at, night);
    }
    painter.fillRect(out.rect(), shade);
    painter.drawImage(0, 0, backdrop(glow, size, true));
    return out;
}

QImage StageImages::moon(double phase, const QSize &requestedSize) const
{
    QImage out = QImage(kDir + QStringLiteral("moon.png")).convertToFormat(QImage::Format_ARGB32_Premultiplied);
    if (out.isNull())
        return {};
    if (requestedSize.height() > 0)
        out = out.scaledToHeight(requestedSize.height(), Qt::SmoothTransformation);
    // The dark side keeps a little of the picture, as earthshine does.
    const double radius = out.height() / 2.0;
    for (int y = 0; y < out.height(); ++y) {
        QRgb *line = reinterpret_cast<QRgb *>(out.scanLine(y));
        for (int x = 0; x < out.width(); ++x) {
            if (moonLit((x + 0.5 - out.width() / 2.0) / radius, (y + 0.5 - radius) / radius, phase))
                continue;
            const QRgb p = line[x];
            line[x] = qRgba(qRed(p) * 18 / 100, qGreen(p) * 18 / 100, qBlue(p) * 18 / 100, qAlpha(p));
        }
    }
    return out;
}

QImage StageImages::universe(const QString &name, int radius, const QSize &requestedSize)
{
    const QImage picture(kDir + QStringLiteral("universe/") + name + QStringLiteral(".png"));
    if (picture.isNull())
        return {};
    const QSize size = requestedSize.isEmpty() ? picture.size() : requestedSize;
    QImage out(size, QImage::Format_ARGB32_Premultiplied);
    out.fill(Qt::transparent);
    QPainter painter(&out);
    painter.setRenderHint(QPainter::Antialiasing);
    // The picture as a brush, not under a clip: its corners are smooth.
    painter.setPen(Qt::NoPen);
    painter.setBrush(picture.scaled(size, Qt::IgnoreAspectRatio, Qt::SmoothTransformation));
    painter.drawRoundedRect(QRectF(QPointF(0, 0), QSizeF(size)), radius, radius);
    return out;
}

QImage StageImages::scene(const QString &name, const QSize &requestedSize)
{
    QImage out = universe(name, 0, requestedSize);
    if (out.isNull())
        return {};
    // Clear at its top, its foot and its left side, where the bar, the arc
    // and the words are: a stop is a part of its side and how much shows.
    QPainter painter(&out);
    painter.setCompositionMode(QPainter::CompositionMode_DestinationIn);
    const auto fade = [&](const QPointF &to, std::initializer_list<std::pair<double, int>> stops) {
        QLinearGradient ramp(QPointF(0, 0), to);
        for (const auto &[at, shown] : stops)
            ramp.setColorAt(at, QColor(0, 0, 0, shown));
        painter.fillRect(out.rect(), ramp);
    };
    fade(QPointF(0, out.height()), {{0.03, 0}, {0.17, 255}, {0.76, 255}, {0.94, 0}});
    fade(QPointF(out.width(), 0), {{0.0, 0}, {0.294, 255}});
    return out;
}

QImage StageImages::tint(QRgb colour, double at, const QSize &requestedSize)
{
    const QSize size = requestedSize.isEmpty() ? QSize(kWidth / 4, kHeight / 4) : requestedSize;
    QImage out(size, QImage::Format_ARGB32_Premultiplied);
    out.fill(Qt::transparent);
    // An ellipse a little above the middle, gone at rather more than half
    // the way to the screen's farthest corner from its centre.
    constexpr double kDown = 0.44, kReach = 0.57 * M_SQRT2, kStrength = 0.45;
    const double across = qMax(at, 1 - at) * kReach, down = qMax(kDown, 1 - kDown) * kReach;
    QRadialGradient light(QPointF(0, 0), 1);
    const QColor c = QColor::fromRgb(colour);
    light.setColorAt(0, QColor(c.red(), c.green(), c.blue(), qRound(kStrength * 255)));
    light.setColorAt(1, QColor(c.red(), c.green(), c.blue(), 0));
    QPainter painter(&out);
    painter.scale(size.width(), size.height());
    painter.translate(at, kDown);
    painter.scale(across, down);
    painter.fillRect(QRectF(-1, -1, 2, 2), light);
    return out;
}

QImage StageImages::shadow(int blur, int radius, const QSize &requestedSize)
{
    const QSizeF box(requestedSize.width() - 6 * blur, requestedSize.height() - 6 * blur);
    if (box.isEmpty())
        return {};
    QImage shape(requestedSize, QImage::Format_Grayscale8);
    shape.fill(Qt::black);
    {
        QPainter painter(&shape);
        painter.setRenderHint(QPainter::Antialiasing);
        painter.setPen(Qt::NoPen);
        painter.setBrush(Qt::white);
        painter.drawRoundedRect(QRectF(QPointF(3 * blur, 3 * blur), box), radius, radius);
    }
    if (blur > 0) {
        const std::vector<float> soft = smoothed(shape, blur);
        for (int y = 0; y < shape.height(); ++y) {
            uchar *line = shape.scanLine(y);
            for (int x = 0; x < shape.width(); ++x)
                line[x] = uchar(qBound(0, qRound(soft[size_t(y) * shape.width() + x]), 255));
        }
    }
    return tinted(shape, qRgb(0, 0, 0));
}
