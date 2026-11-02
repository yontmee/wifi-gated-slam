FROM ubuntu:22.04
WORKDIR /opt/visual_baseline
COPY . .
ARG JOBS=2
RUN JOBS=${JOBS} bash scripts/build.sh
ENV LD_LIBRARY_PATH=/opt/visual_baseline/output/toolchain/install/lib
ENTRYPOINT ["python3", "/opt/visual_baseline/scripts/process_session.py"]
