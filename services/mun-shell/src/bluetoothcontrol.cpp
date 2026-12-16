#include "bluetoothcontrol.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QRegularExpression>

namespace {

const QString kBluetoothHelper = QStringLiteral("/usr/local/libexec/mun-bluetooth");

// What the helper prints is read back only in the form its README gives.
bool isAddress(const QString &address)
{
    static const QRegularExpression form(QStringLiteral("^[0-9A-F]{2}(?::[0-9A-F]{2}){5}$"));
    return form.match(address).hasMatch();
}

QVariantList devicesOf(const QJsonArray &array)
{
    QVariantList devices;
    for (const QJsonValue &value : array) {
        const QJsonObject device = value.toObject();
        const QString address = device.value(QStringLiteral("address")).toString();
        if (!isAddress(address))
            continue;
        const QString name = device.value(QStringLiteral("name")).toString();
        devices.append(QVariantMap{{QStringLiteral("address"), address},
                                   {QStringLiteral("name"), name.isEmpty() ? address : name},
                                   {QStringLiteral("icon"), device.value(QStringLiteral("icon")).toString()},
                                   {QStringLiteral("kind"), device.value(QStringLiteral("kind")).toString()},
                                   {QStringLiteral("blocked"), device.value(QStringLiteral("blocked")).toBool()},
                                   {QStringLiteral("connected"), device.value(QStringLiteral("connected")).toBool()}});
    }
    return devices;
}

} // namespace

// Nothing is asked until Settings › Controllers is shown, or until the stage
// looks for a controller with none to drive it (qml/stage/Pairing.qml).
BluetoothControl::BluetoothControl(QObject *parent)
    : QObject(parent)
{
}

void BluetoothControl::run(const QStringList &words, const QByteArray &input,
                           std::function<void(int, const QByteArray &, const QString &)> done)
{
    auto *process = new QProcess(this);
    process->setProgram(QStringLiteral("sudo"));
    // -n: never prompt; a missing rule fails at once instead of waiting.
    process->setArguments(QStringList{QStringLiteral("-n"), kBluetoothHelper} + words);
    connect(process, &QProcess::started, process, [process, input] {
        if (!input.isEmpty())
            process->write(input);
        process->closeWriteChannel();
    });
    connect(process, &QProcess::finished, this, [process, done](int code, QProcess::ExitStatus status) {
        const QByteArray out = process->readAllStandardOutput();
        const QString err = QString::fromUtf8(process->readAllStandardError()).trimmed();
        process->deleteLater();
        done(status == QProcess::NormalExit ? code : -1, out, err);
    });
    connect(process, &QProcess::errorOccurred, this, [process, done](QProcess::ProcessError error) {
        if (error != QProcess::FailedToStart)
            return;
        const QString why = QStringLiteral("could not run sudo: %1").arg(process->errorString());
        process->deleteLater();
        done(-1, QByteArray(), why);
    });
    process->start();
}

void BluetoothControl::refresh()
{
    if (m_reading || m_busy)
        return;
    m_reading = true;
    run({QStringLiteral("state")}, QByteArray(), [this](int code, const QByteArray &out, const QString &) {
        m_reading = false;
        const QJsonObject state = QJsonDocument::fromJson(out).object();
        if (code != 0 || state.isEmpty())
            return;
        m_available = true;
        m_adapter = state.value(QStringLiteral("adapter")).toBool();
        m_devices = devicesOf(state.value(QStringLiteral("devices")).toArray());
        emit changed();
    });
}

void BluetoothControl::scan()
{
    if (m_scanning || m_busy)
        return;
    m_scanning = true;
    m_found.clear();
    emit changed();
    run({QStringLiteral("scan")}, QByteArray(), [this](int code, const QByteArray &out, const QString &err) {
        m_scanning = false;
        if (code == 0)
            m_found = devicesOf(QJsonDocument::fromJson(out).array());
        else
            qWarning("mun-shell: bluetooth: scan: status %d: %s", code, qPrintable(err));
        emit changed();
        refresh();
    });
}

void BluetoothControl::request(const QString &what, const QString &address)
{
    if (m_busy || !isAddress(address))
        return;
    m_busy = true;
    m_lastCode = 0;
    m_lastError.clear();
    emit changed();
    const QByteArray input = QJsonDocument(QJsonObject{{QStringLiteral("address"), address}}).toJson(QJsonDocument::Compact);
    run({what}, input, [this, what](int code, const QByteArray &out, const QString &err) {
        m_busy = false;
        const bool ok = code == 0;
        if (!ok) {
            m_lastCode = code;
            m_lastError = err.isEmpty() ? QStringLiteral("mun-bluetooth %1 exited with status %2").arg(what).arg(code) : err;
        }
        const QString name = QJsonDocument::fromJson(out).object().value(QStringLiteral("name")).toString();
        if (ok && what == QLatin1String("pair")) {
            // The device paired leaves the list of those found.
            const QString address = QJsonDocument::fromJson(out).object().value(QStringLiteral("address")).toString();
            QVariantList left;
            for (const QVariant &device : std::as_const(m_found))
                if (device.toMap().value(QStringLiteral("address")).toString() != address)
                    left.append(device);
            m_found = left;
        }
        emit changed();
        emit finished(ok, what, code, name);
        refresh();
    });
}

void BluetoothControl::pair(const QString &address)
{
    request(QStringLiteral("pair"), address);
}

void BluetoothControl::forget(const QString &address)
{
    request(QStringLiteral("forget"), address);
}

void BluetoothControl::disconnectDevice(const QString &address)
{
    request(QStringLiteral("disconnect"), address);
}

void BluetoothControl::connectDevice(const QString &address)
{
    request(QStringLiteral("connect"), address);
}

void BluetoothControl::release()
{
    if (m_busy)
        return;
    m_busy = true;
    emit changed();
    run({QStringLiteral("release")}, QByteArray(), [this](int code, const QByteArray &, const QString &err) {
        m_busy = false;
        if (code != 0)
            qWarning("mun-shell: bluetooth: release: status %d: %s", code, qPrintable(err));
        emit changed();
        emit finished(code == 0, QStringLiteral("release"), code, QString());
        refresh();
    });
}
