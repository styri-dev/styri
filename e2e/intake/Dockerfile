# The intake scenarios (README.md here), inside Styri's own image: the same Mosquitto,
# ROS 2 and Python a site runs, plus pytest and openssl.
ARG STYRI_IMAGE=styri-core:dev
FROM ${STYRI_IMAGE}
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3-pytest python3-pytest-xdist openssl && rm -rf /var/lib/apt/lists/*
USER 10001
WORKDIR /intake
