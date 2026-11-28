// Quick setting: switch between SIM 1 and SIM 2 with a23xq-sim.
import QtQuick
import org.kde.plasma.private.mobileshell.quicksettingsplugin as QS
import org.kde.plasma.plasma5support as P5Support

QS.QuickSetting {
    id: root
    property int slot: 0
    property bool busy: false

    text: slot > 0 ? i18n("SIM %1", slot) : i18n("SIM")
    icon: "network-mobile"
    status: busy ? i18n("Switching…")
                 : slot > 0 ? i18n("Tap to use SIM %1", 3 - slot) : ""
    enabled: slot === 2

    P5Support.DataSource {
        id: exec
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source)
            if (source === "/usr/local/bin/a23xq-sim") {
                const s = parseInt(data["stdout"])
                if (s === 1 || s === 2)
                    root.slot = s
            } else {
                root.busy = false
                refresh()
            }
        }
    }

    function refresh() {
        exec.connectSource("/usr/local/bin/a23xq-sim")
    }

    function toggle() {
        if (busy || slot === 0)
            return
        busy = true
        exec.connectSource("sudo -n /usr/local/bin/a23xq-sim " + (3 - slot))
    }

    Component.onCompleted: refresh()
}
