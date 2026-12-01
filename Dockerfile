FROM python:3.12-slim
WORKDIR /app
COPY radar.py browser_reader.py rest_app.py parts_catalog.py maintenance.py repairs.py dashboard.py dashboard.html radar.css radar.js filters.py car_catalog.json city_catalog.json.gz vehicle_generations.json.gz vehicle_generations_extra.json garage.webp ./
COPY generation_photos/ ./generation_photos/
RUN useradd --uid 10001 --no-create-home radar && mkdir /data && chown radar:radar /data
USER radar
ENV RADAR_DATA=/data RADAR_WEB_HOST=0.0.0.0 PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=8s --start-period=60s --retries=3 CMD ["python","/app/maintenance.py","health"]
CMD ["python","/app/radar.py"]
