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
PoolSize=1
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

systemctl enable sshd systemd-networkd NetworkManager ModemManager bluetooth phosh \
	serial-getty@ttyGS0 >/dev/null 2>&1
systemctl set-default graphical.target >/dev/null
systemctl disable systemd-networkd-wait-online >/dev/null 2>&1 || true
echo "arch-setup: done"
