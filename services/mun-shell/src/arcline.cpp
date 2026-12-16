#include "arcline.h"

#include <QLinearGradient>
#include <QPainter>
#include <QPainterPath>

ArcLine::ArcLine(QQuickItem *parent) : QQuickPaintedItem(parent)
{
    setAntialiasing(true);
    connect(this, &ArcLine::changed, this, [this] { update(); });
    connect(this, &QQuickItem::widthChanged, this, [this] { update(); });
    connect(this, &QQuickItem::heightChanged, this, [this] { update(); });
}

qreal ArcLine::yAt(qreal x) const
{
    const qreal half = width() / 2;
    if (half <= 0)
        return m_peak;
    const qreal t = (x - half) / half;
    return m_peak + m_drop * t * t;
}

void ArcLine::paint(QPainter *painter)
{
    if (width() <= 0)
        return;
    QPainterPath path;
    const int steps = 96;
    for (int i = 0; i <= steps; ++i) {
        const qreal x = width() * i / steps;
        if (i == 0)
            path.moveTo(x, yAt(x));
        else
            path.lineTo(x, yAt(x));
    }
    const auto clear = [](QColor colour) { colour.setAlpha(0); return colour; };
    const auto faded = [](QColor colour, qreal alpha) { colour.setAlphaF(colour.alphaF() * alpha); return colour; };
    painter->setRenderHint(QPainter::Antialiasing);

    // The line itself: absent at the edges, whole across the middle half.
    QLinearGradient across(0, 0, width(), 0);
    across.setColorAt(0.06, clear(m_line));
    across.setColorAt(0.26, m_line);
    across.setColorAt(0.74, m_line);
    across.setColorAt(0.94, clear(m_line));
    painter->setPen(QPen(QBrush(across), m_thickness, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
    painter->drawPath(path);

    if (m_litReach <= 0)
        return;
    // The lit stretch, with a wider and fainter stroke under it as its halo.
    const auto litStroke = [&](qreal thickness, qreal alpha) {
        QLinearGradient light(m_litAt - m_litReach, 0, m_litAt + m_litReach, 0);
        light.setColorAt(0, clear(m_lit));
        light.setColorAt(0.5, faded(m_lit, alpha));
        light.setColorAt(1, clear(m_lit));
        painter->setPen(QPen(QBrush(light), thickness, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
        painter->drawPath(path);
    };
    litStroke(m_thickness * 5, 0.22);
    litStroke(m_thickness * 1.4, 1);
}
