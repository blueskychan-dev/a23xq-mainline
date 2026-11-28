#!/bin/bash
# Configure the Arch Linux ARM rootfs for a23xq (run inside the chroot, as root):
#   /root/archroot.sh /bin/bash /tmp/arch-setup.sh "<ssh public key>"
# Phosh autologin for user "alarm", USB networking (usb0 172.16.42.1 + DHCP for the PC),
# SSH (keys only), serial console on the USB gadget.
set -eu
KEY=$1

echo a23xq > /etc/hostname
ln -sf /usr/share/zoneinfo/Asia/Bangkok /etc/localtime
sed -i 's/^#en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen && locale-gen >/dev/null
echo LANG=en_US.UTF-8 > /etc/locale.conf

# Users: root has no password login (SSH key only); alarm gets a numeric
# password because the Phosh lock screen is a PIN pad. CHANGE IT: passwd alarm
passwd -l root >/dev/null
echo 'alarm:1234' | chpasswd
usermod -aG wheel,video,input,audio,network alarm 2>/dev/null || true
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/wheel && chmod 440 /etc/sudoers.d/wheel
for h in /root /home/alarm; do
	mkdir -p $h/.ssh && echo "$KEY" > $h/.ssh/authorized_keys && chmod 700 $h/.ssh && chmod 600 $h/.ssh/authorized_keys
done
chown -R alarm:alarm /home/alarm/.ssh
cat > /etc/ssh/sshd_config.d/10-a23xq.conf <<'EOF'
PermitRootLogin prohibit-password
PasswordAuthentication no
AllowTcpForwarding yes
EOF

# USB networking: systemd-networkd owns usb0 (static IP + built-in DHCP server
# that hands 172.16.42.2 to the PC); NetworkManager handles everything else (WiFi, modem).
mkdir -p /etc/systemd/network /etc/NetworkManager/conf.d
cat > /etc/systemd/network/20-usb0.network <<'EOF'
[Match]
Name=usb0

[Network]
Address=172.16.42.1/24
DHCPServer=yes
ConfigureWithoutCarrier=yes

[DHCPServer]
PoolOffset=2
PoolSize=20
EmitDNS=no
EmitRouter=no
EOF
cat > /etc/NetworkManager/conf.d/10-usb0-unmanaged.conf <<'EOF'
[keyfile]
unmanaged-devices=interface-name:usb0
EOF
rm -f /etc/systemd/network/en*.network /etc/systemd/network/eth*.network

# Internet over the PC tunnel (scripts on the PC forward 127.0.0.1:8888 to a proxy):
# only set the proxy when the tunnel is actually there.
cat > /etc/profile.d/pc-proxy.sh <<'EOF'
if (exec 3<>/dev/tcp/127.0.0.1/8888) 2>/dev/null; then
	export http_proxy=http://127.0.0.1:8888 https_proxy=http://127.0.0.1:8888
fi
EOF
grep -q '^DisableSandbox' /etc/pacman.conf || sed -i '/^\[options\]/a DisableSandbox' /etc/pacman.conf

# Phosh: system service with autologin for alarm (upstream phosh.service)
cat > /etc/systemd/system/phosh.service <<'EOF'
[Unit]
Description=Phosh phone shell
Wants=dbus.socket
After=dbus.socket systemd-user-sessions.service systemd-logind.service

[Service]
Type=simple
ExecStart=/usr/bin/phosh-session
User=alarm
WorkingDirectory=~
PAMName=phosh
TTYPath=/dev/tty7
StandardInput=tty-fail
StandardOutput=journal
StandardError=journal
TTYReset=yes
TTYVHangup=yes
TTYVTDisallocate=yes
UtmpIdentifier=tty7
UtmpMode=user
Restart=always
RestartSec=5s

[Install]
Alias=display-manager.service
EOF
cat > /etc/pam.d/phosh <<'EOF'
auth     required pam_unix.so nullok
account  required pam_unix.so
password required pam_unix.so
session  required pam_unix.so
session  optional pam_systemd.so
-session optional pam_gnome_keyring.so auto_start
EOF

# phoc waits for its logind session to become active: tty7 must be the foreground VT.
sed -i '/^ExecStart=\/usr\/bin\/phosh-session/i ExecStartPre=+/usr/bin/chvt 7' /etc/systemd/system/phosh.service
# Phosh handles the power key itself; logind would power off on a short press.
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandlePowerKey=ignore\nHandlePowerKeyLongPress=poweroff\n' > /etc/systemd/logind.conf.d/10-a23xq.conf

# Qualcomm remote services: rmtfs serves RAM copies of the modem partitions
# (/var/lib/rmtfs/modem_fs{1,2,g,c}, never the real ones: no -P), tqftpserv the
# modem firmware files. Both built from linux-msm sources (github.com/linux-msm).
mkdir -p /etc/systemd/system/rmtfs.service.d
printf '[Service]\nExecStart=\nExecStart=/usr/bin/rmtfs -r -s -o /var/lib/rmtfs -v\n' > /etc/systemd/system/rmtfs.service.d/a23xq.conf

# Dual SIM (DSDS): ModemManager handles one SIM and keeps re-creating the modem
# when both slots are active. Power slot 2 off (runtime only) before it starts.
cat > /usr/local/bin/a23xq-sim-slot2-off <<'EOF'
#!/bin/sh
for i in $(seq 1 60); do
	qmicli -d qrtr://0 --uim-get-card-status >/dev/null 2>&1 && break
	sleep 1
done
qmicli -d qrtr://0 --uim-sim-power-off=2 || true
EOF
chmod +x /usr/local/bin/a23xq-sim-slot2-off
mkdir -p /etc/systemd/system/ModemManager.service.d
printf '[Service]\nExecStartPre=-/usr/local/bin/a23xq-sim-slot2-off\n' > /etc/systemd/system/ModemManager.service.d/a23xq-sim.conf
# After resume ModemManager re-probes all modems and doesn't find the QRTR one
# again; keep it across suspend instead.
printf '[Service]\nExecStart=\nExecStart=/usr/bin/ModemManager --test-quick-suspend-resume\n' > /etc/systemd/system/ModemManager.service.d/a23xq-suspend.conf

# Factory BT/WiFi addresses: from Samsung efs (/bluetooth/bt_addr,
# /wifi/.mac.info), stored on the device only as /etc/a23xq/macs
# (BT=xx:..  WIFI=xx:..). Without a BD address the WCN3988 stays unconfigured.
cat > /usr/local/bin/a23xq-bt-addr <<'EOF'
#!/bin/sh
. /etc/a23xq/macs
for i in $(seq 1 30); do btmgmt info 2>/dev/null | grep -q hci0 && break; sleep 1; done
btmgmt --index 0 public-addr "$BT"
EOF
chmod +x /usr/local/bin/a23xq-bt-addr
cat > /etc/systemd/system/a23xq-bt-addr.service <<'EOF'
[Unit]
Description=Set the Bluetooth public address (a23xq)
Before=bluetooth.service
After=sys-subsystem-bluetooth-devices-hci0.device
ConditionPathExists=/etc/a23xq/macs

[Service]
Type=oneshot
ExecStart=/usr/local/bin/a23xq-bt-addr

[Install]
WantedBy=bluetooth.service
EOF
if [ -f /etc/a23xq/macs ]; then
	. /etc/a23xq/macs
	printf '[Match]\nDriver=ath10k_snoc\n\n[Link]\nMACAddressPolicy=none\nMACAddress=%s\n' "$WIFI" \
		> /etc/systemd/network/10-a23xq-wlan.link
fi
printf '[device]\nwifi.scan-rand-mac-address=no\n\n[connection]\nwifi.cloned-mac-address=preserve\n' \
	> /etc/NetworkManager/conf.d/20-a23xq-mac.conf

flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo 2>/dev/null || true

systemctl enable sshd systemd-networkd NetworkManager ModemManager bluetooth phosh \
	serial-getty@ttyGS0 rmtfs tqftpserv a23xq-bt-addr systemd-timesyncd >/dev/null 2>&1
systemctl set-default graphical.target >/dev/null
systemctl disable systemd-networkd-wait-online >/dev/null 2>&1 || true
echo "arch-setup: done"
