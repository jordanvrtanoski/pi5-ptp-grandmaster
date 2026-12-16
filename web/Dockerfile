FROM python:3.13-slim
RUN groupadd -g 10001 gm && useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin gm
WORKDIR /app
COPY server.py /app/
COPY static /app/static
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD ["python3","-c","import urllib.request as u;u.urlopen('http://127.0.0.1:8080/api/status',timeout=4)"]
CMD ["python3","-u","-I","server.py"]
