// The navigation arc's line: a shallow curve across the bottom of the
// screen that fades towards both edges and is lit, in the accent colour,
// around the chosen destination. Painted into an image only when one of its
// properties changes; at rest it costs nothing.
//
// The curve is y = peak + drop * ((x - width/2) / (width/2))^2, in the
// item's own coordinates; NavArc.qml places its nodes with the same
// formula (yAt).
#pragma once

#include <QColor>
#include <QQuickPaintedItem>
#include <QtQml/qqmlregistration.h>

class ArcLine : public QQuickPaintedItem {
    Q_OBJECT
    QML_ELEMENT
    Q_PROPERTY(qreal peak MEMBER m_peak NOTIFY changed)
    Q_PROPERTY(qreal drop MEMBER m_drop NOTIFY changed)
    Q_PROPERTY(qreal thickness MEMBER m_thickness NOTIFY changed)
    // Where the line is lit, and how far to each side, in the item's pixels.
    Q_PROPERTY(qreal litAt MEMBER m_litAt NOTIFY changed)
    Q_PROPERTY(qreal litReach MEMBER m_litReach NOTIFY changed)
    Q_PROPERTY(QColor line MEMBER m_line NOTIFY changed)
    Q_PROPERTY(QColor lit MEMBER m_lit NOTIFY changed)

public:
    explicit ArcLine(QQuickItem *parent = nullptr);
    void paint(QPainter *painter) override;
    Q_INVOKABLE qreal yAt(qreal x) const;

signals:
    void changed();

private:
    qreal m_peak = 0;
    qreal m_drop = 0;
    qreal m_thickness = 2;
    qreal m_litAt = 0;
    qreal m_litReach = 0;
    QColor m_line;
    QColor m_lit;
};
