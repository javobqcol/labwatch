// SPDX-License-Identifier: GPL-3.0-or-later
// Minimal session-bus-only screenshot extension for GNOME Shell 45+ (Wayland).
// Exports org.labwatch.Capture (/org/labwatch/Capture) with strict /tmp/lw_cap_ confinement.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const IFACE_XML = `
<node>
  <interface name="org.labwatch.Capture">
    <method name="Screenshot">
      <arg type="s" direction="in" name="path"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
  </interface>
</node>`;

export default class LabWatchCaptureExtension extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE_XML, this);
        this._dbus.export(Gio.DBus.session, '/org/labwatch/Capture');
        this._ownerId = Gio.DBus.own_name(
            Gio.BusType.SESSION,
            'org.labwatch.Capture',
            Gio.BusNameOwnerFlags.NONE,
            null,
            null,
            null,
        );
    }

    disable() {
        if (this._ownerId) {
            Gio.DBus.unown_name(this._ownerId);
            this._ownerId = null;
        }
        if (this._dbus) {
            this._dbus.unexport();
            this._dbus = null;
        }
    }

    ScreenshotAsync([outPath], invocation) {
        if (
            typeof outPath !== 'string' ||
            !outPath.startsWith('/tmp/lw_cap_') ||
            outPath.includes('..') ||
            !outPath.endsWith('.png')
        ) {
            invocation.return_value(GLibVariantBool(false));
            return;
        }
        try {
            const file = Gio.File.new_for_path(outPath);
            const stream = file.replace(null, false, Gio.FileCreateFlags.PRIVATE, null);
            const shooter = new Shell.Screenshot();
            shooter.screenshot(false, stream, (_obj, res) => {
                let ok = false;
                try {
                    const [success] = shooter.screenshot_finish(res);
                    ok = Boolean(success);
                } catch (_err) {
                    ok = false;
                } finally {
                    try {
                        stream.close(null);
                    } catch (_e) {
                        // ignore close error
                    }
                }
                invocation.return_value(GLibVariantBool(ok));
            });
        } catch (_err) {
            invocation.return_value(GLibVariantBool(false));
        }
    }
}

function GLibVariantBool(val) {
    return new GLib.Variant('(b)', [Boolean(val)]);
}
