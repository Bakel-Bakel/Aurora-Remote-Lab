ARG ROS_DISTRO=humble
FROM ros:${ROS_DISTRO}
ARG ROS_DISTRO
ENV ROS_DISTRO=${ROS_DISTRO}

RUN apt-get update && apt-get install -y --no-install-recommends \
        openssh-server nano vim less iproute2 iputils-ping python3-pip \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash student
# To allow students to apt-install inside their sandbox, uncomment (breaks immutability):
# RUN echo 'student ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/student

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
