# The intake scenarios (README.md here), inside Styri's own image: the same Mosquitto,
# ROS 2 and Python a site runs, plus pytest, openssl and tc. BROKER puts another make of broker
# beside Mosquitto; run.sh builds only the one it's asked for.
ARG STYRI_IMAGE=styri-core:dev
ARG BROKER=mosquitto

FROM ${STYRI_IMAGE} AS base
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3-pytest python3-pytest-xdist openssl iproute2 libcap2-bin \
 && rm -rf /var/lib/apt/lists/* && setcap cap_net_admin+ep "$(readlink -f "$(command -v tc)")"

FROM base AS with-mosquitto

FROM base AS with-emqx
COPY --from=emqx/emqx:5.8.6 /opt/emqx /opt/emqx
RUN chmod -R a+rX /opt/emqx

# HiveMQ's community edition, and its own open source extension for logins and rights: without one it lets everyone do everything.
FROM base AS with-hivemq
COPY --from=hivemq/hivemq-ce:2025.5 /opt/java/openjdk /opt/java
COPY --from=hivemq/hivemq-ce:2025.5 /opt/hivemq /opt/hivemq
ADD https://github.com/hivemq/hivemq-file-rbac-extension/releases/download/4.6.21/hivemq-file-rbac-extension-4.6.21.zip /tmp/rbac.zip
RUN python3 -m zipfile -e /tmp/rbac.zip /opt/hivemq-extensions && rm /tmp/rbac.zip && chmod -R a+rX /opt/hivemq /opt/hivemq-extensions /opt/java

FROM base AS with-rabbitmq
COPY --from=rabbitmq:4.1 /opt/erlang /opt/erlang
COPY --from=rabbitmq:4.1 /opt/openssl /opt/openssl
COPY --from=rabbitmq:4.1 /opt/rabbitmq /opt/rabbitmq
RUN chmod -R a+rX /opt/rabbitmq /opt/erlang

# VerneMQ from its source, which is Apache-2.0: its ready-made packages come with terms of their own.
FROM erlang:27 AS vernemq
RUN apt-get update && apt-get install -y --no-install-recommends libsnappy-dev cmake build-essential git
RUN git clone --depth 1 --branch 2.2.1 https://github.com/vernemq/vernemq.git /src && cd /src && make rel
FROM base AS with-vernemq
RUN apt-get update && apt-get install -y --no-install-recommends libsnappy1v5 && rm -rf /var/lib/apt/lists/*
COPY --from=vernemq /src/_build/default/rel/vernemq /opt/vernemq
RUN chmod -R a+rX /opt/vernemq

FROM with-${BROKER}
ARG BROKER=mosquitto
ENV INTAKE_BROKER=${BROKER}
USER 10001
WORKDIR /intake
