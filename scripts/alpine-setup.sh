#!/bin/sh
# One-time setup of the Alpine rootfs on userdata (LABEL=a23root), run on the
# phone from the initramfs shell, with the rootfs mounted at /mnt:
#   sh alpine-setup.sh "<ssh public key>"
# Packages: fetched on the PC (scripts/apk-fetch.sh) and copied to $R/root/pkgs,
# because the PC firewall blocks connections from the phone. apk still checks
# each package's signature against the Alpine keys in the rootfs.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
R=/mnt
KEY=$1
PKGS="alpine-base openrc busybox-openrc busybox-extras openssh e2fsprogs util-linux htop nano bash"

for d in proc sys dev; do mountpoint -q $R/$d || mount --bind /$d $R/$d; done
echo "nameserver 1.1.1.1" > $R/etc/resolv.conf

chroot $R /bin/sh -eu <<EOF
apk add --no-network /root/pkgs/*.apk
# keep only the top-level packages in world (the rest are dependencies)
echo "$PKGS" | tr ' ' '\n' > /etc/apk/world
apk fix --no-network
EOF

# --- system config ---
echo a23xq > $R/etc/hostname
printf '127.0.0.1\tlocalhost a23xq\n::1\t\tlocalhost a23xq\n' > $R/etc/hosts
cat > $R/etc/fstab <<'EOF'
LABEL=a23root	/	ext4	rw,relatime	0 1
EOF

# USB network: the initramfs already brought up usb0 with the gadget;
# OpenRC keeps the address and serves DHCP to the PC.
cat > $R/etc/network/interfaces <<'EOF'
auto lo
iface lo inet loopback

auto usb0
iface usb0 inet static
	address 172.16.42.1
	netmask 255.255.255.0
EOF
cat > $R/etc/udhcpd.conf <<'EOF'
start 172.16.42.2
end 172.16.42.2
interface usb0
max_leases 1
option subnet 255.255.255.0
lease_file /var/lib/udhcpd/udhcpd.leases
EOF
mkdir -p $R/var/lib/udhcpd && touch $R/var/lib/udhcpd/udhcpd.leases
# Alpine has no udhcpd service script: start it from the "local" service
cat > $R/etc/local.d/udhcpd.start <<'EOF'
#!/bin/sh
udhcpd /etc/udhcpd.conf
EOF
chmod +x $R/etc/local.d/udhcpd.start

# Consoles: framebuffer tty1 and the USB serial port (ttyGS0 on the gadget)
sed -i '/^tty[2-6]::/d' $R/etc/inittab
grep -q ttyGS0 $R/etc/inittab || echo 'ttyGS0::respawn:/sbin/getty -L 0 ttyGS0 vt100' >> $R/etc/inittab
grep -q '^ttyGS0$' $R/etc/securetty 2>/dev/null || echo ttyGS0 >> $R/etc/securetty

# SSH: root with the PC's key only
mkdir -p $R/root/.ssh && chmod 700 $R/root/.ssh
echo "$KEY" > $R/root/.ssh/authorized_keys && chmod 600 $R/root/.ssh/authorized_keys
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin prohibit-password/; s/^#\?PasswordAuthentication.*/PasswordAuthentication no/' $R/etc/ssh/sshd_config

# OpenRC services
chroot $R /bin/sh -eu <<'EOF'
for s in devfs dmesg mdev; do rc-update add $s sysinit || echo "WARN: no service $s"; done
for s in hostname bootmisc syslog sysctl networking; do rc-update add $s boot || echo "WARN: no service $s"; done
for s in sshd local; do rc-update add $s default || echo "WARN: no service $s"; done
for s in mount-ro killprocs savecache; do rc-update add $s shutdown || echo "WARN: no service $s"; done
ssh-keygen -A
EOF

for d in dev sys proc; do umount $R/$d; done
sync
echo "alpine-setup: done"
