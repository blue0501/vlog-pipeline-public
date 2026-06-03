FROM python:3.11-slim

# 国内镜像加速 (阿里云内网 HTTP，Debian Bookworm DEB822 格式)
RUN printf 'Types: deb\n\
URIs: http://mirrors.cloud.aliyuncs.com/debian/\n\
Suites: bookworm bookworm-updates\n\
Components: main\n\
\n\
Types: deb\n\
URIs: http://mirrors.cloud.aliyuncs.com/debian-security/\n\
Suites: bookworm-security\n\
Components: main\n' > /etc/apt/sources.list.d/debian.sources

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*

# Python 依赖（国内 pip 镜像）
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -i http://mirrors.cloud.aliyuncs.com/pypi/simple/ --trusted-host mirrors.cloud.aliyuncs.com \
    -r /tmp/requirements.txt

# dreamina CLI
RUN curl -s https://jimeng.jianying.com/cli | bash
ENV PATH="/root/.local/bin:${PATH}"

WORKDIR /app
COPY app/ .

VOLUME ["/root/.dreamina_cli"]
VOLUME ["/app/data"]

CMD ["python3", "pipeline.py"]
