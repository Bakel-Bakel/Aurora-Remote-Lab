#!/usr/bin/env bash
set -e
: "${SSHD_PORT:=22}"
: "${ROS_DOMAIN_ID:=0}"

mkdir -p /home/student/.ssh
printf '%s\n' "${AUTHORIZED_KEY}" > /home/student/.ssh/authorized_keys
chown -R student:student /home/student/.ssh
chmod 700 /home/student/.ssh
chmod 600 /home/student/.ssh/authorized_keys

if ! grep -q 'setup.bash' /home/student/.bashrc; then
  cat >> /home/student/.bashrc <<EOF
source /opt/ros/${ROS_DISTRO}/setup.bash
[ -f /ws/install/setup.bash ] && source /ws/install/setup.bash
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID}
EOF
fi

ssh-keygen -A
mkdir -p /run/sshd
exec /usr/sbin/sshd -D -p "${SSHD_PORT}" \
  -o PasswordAuthentication=no -o PermitRootLogin=no
