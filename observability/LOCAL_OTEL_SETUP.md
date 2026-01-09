# Local OTEL Testing Environment Setup

This guide helps you set up a complete local OpenTelemetry (OTEL) testing environment that mimics production, allowing you to test and validate ATA observability features before deploying to AWS Lambda.

## Services Included

- **Elasticsearch 8.13.4** - OTEL data storage and indexing
- **Kibana 8.13.4** - Elasticsearch data exploration UI
- **OpenTelemetry Collector 0.104.0** - OTEL signal receiver and exporter
- **Grafana 11.1.0** - Visualization and dashboards
- **Prometheus 2.52.0** - Metrics collection and storage

## Prerequisites

- Docker and Docker Compose (v3.8 or later)
- 4GB+ available RAM (recommended 6GB)
- 10GB+ available disk space
- Port availability: 9200, 5601, 4317, 4318, 3000, 9090

## Quick Start

### 1. Load Environment Variables

```bash
# Copy .env configuration (already created as .env.local-otel)
export $(cat .env.local-otel | xargs)

# Or source it directly in your shell
source .env.local-otel
```

### 2. Start the Services

```bash
# Navigate to project root
cd /Users/malond871@cable.comcast.com/Documents/Github/ATA_Workspace

# Start all services in detached mode
docker-compose up -d

# Or with verbose output (recommended for first-time setup)
docker-compose up

# Check service health
docker-compose ps
```

### 3. Wait for Services to Be Healthy

```bash
# Monitor startup progress
docker-compose logs -f

# Check individual service health
docker-compose ps

# Expected output:
# NAME                COMMAND                  SERVICE             STATUS
# ata-elasticsearch   ".../bin/elasticsearch"  elasticsearch       Up (healthy)
# ata-kibana          ".../bin/kibana-docker"  kibana             Up (healthy)
# ata-otel-collector  "/otelcontribcol ..."    otel-collector     Up
# ata-grafana         "/run.sh"                grafana            Up (healthy)
# ata-prometheus      "/bin/prometheus ..."    prometheus         Up
```

Elasticsearch typically takes 30-60 seconds to initialize. The system waits for health checks to pass.

## Service Access URLs

Once services are running:

| Service | URL | Default Credentials |
|---------|-----|-------------------|
| **Grafana** | http://localhost:3000 | admin / `ata-grafana-admin` |
| **Kibana** | http://localhost:5601 | elastic / `ata-elastic-password` |
| **Elasticsearch** | http://localhost:9200 | elastic / `ata-elastic-password` |
| **Prometheus** | http://localhost:9090 | (no auth) |
| **OTEL Collector Metrics** | http://localhost:8889 | (no auth) |

## Testing OTEL Integration with ATA

### 1. Configure Your Local ATA Application

Update your environment to point to the local OTEL Collector:

```bash
# In your ATA application's environment
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
export OTEL_SERVICE_NAME=ata-analysis
export OTEL_SERVICE_NAMESPACE=ata-local
```

### 2. Send Test Data to OTEL Collector

```bash
# Example: Send a trace via OTLP HTTP
curl -X POST http://localhost:4318/v1/traces \
  -H "Content-Type: application/json" \
  -d '{
    "resourceSpans": [{
      "resource": {
        "attributes": [
          {
            "key": "service.name",
            "value": {"stringValue": "ata-analysis"}
          }
        ]
      },
      "scopeSpans": [{
        "scope": {
          "name": "test-scope"
        },
        "spans": [{
          "traceId": "0af7651916cd43dd8448eb211c80319c",
          "spanId": "b9c7c745d6b5e9a6",
          "name": "test-operation",
          "startTimeUnixNano": "'$(date +%s%N)'",
          "endTimeUnixNano": "'$(date +%s%N)'",
          "status": {
            "code": 0
          }
        }]
      }]
    }]
  }'
```

### 3. View Data in Kibana

1. Open Kibana: http://localhost:5601
2. Log in with: elastic / `ata-elastic-password`
3. Navigate to **Discover** to see ingested logs
4. Create data views for `ata-logs*` (logs) and `ata-results*` (analysis results)
5. Use Kibana's visualization tools to explore the data

### 4. View Dashboards in Grafana

1. Open Grafana: http://localhost:3000
2. Log in with: admin / `ata-grafana-admin`
3. Navigate to **Dashboards** → **ATA** folder
4. View the **ATA Observability Dashboard** to see:
   - ATA operations over time
   - Total traces by service
   - Span distribution by kind
   - Average span duration

## Running Local Tests

### 1. Test with Mock OTEL Data

```bash
# Run a simple Python test that sends OTEL data
python3 << 'EOF'
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

# Configure exporter to send to local collector
exporter = OTLPSpanExporter(
    endpoint="http://localhost:4318",
    headers={"Content-Type": "application/json"}
)

# Set up tracer provider
tracer_provider = TracerProvider()
tracer_provider.add_span_processor(BatchSpanProcessor(exporter))
trace.set_tracer_provider(tracer_provider)

# Create a tracer and send spans
tracer = trace.get_tracer(__name__)
with tracer.start_as_current_span("test-span") as span:
    span.set_attribute("test.attribute", "test-value")
    span.set_attribute("service.name", "ata-analysis")
    print("✅ Test span sent successfully")

tracer_provider.force_flush()
EOF
```

### 2. Monitor Logs in Real-Time

```bash
# View all service logs
docker-compose logs -f

# View specific service logs
docker-compose logs -f elasticsearch
docker-compose logs -f otel-collector
docker-compose logs -f grafana
```

### 3. Check OTEL Collector Status

```bash
# View collector metrics endpoint
curl http://localhost:8889/metrics | head -20

# Check health
curl http://localhost:13133

# Expected response: {"status":"Server running."}
```

## Configuration

### Environment Variables

All configurable options are in `.env.local-otel`:

```bash
# Elasticsearch
ELASTIC_PASSWORD=ata-elastic-password           # Elasticsearch password
ELASTICSEARCH_HOST=elasticsearch                # Hostname (Docker network)
ELASTICSEARCH_PORT=9200                         # Port

# OTEL Configuration
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318  # Collector HTTP endpoint
OTEL_SERVICE_NAME=ata-analysis                      # Service identifier
OTEL_SERVICE_NAMESPACE=ata-local                    # Namespace/environment

# Grafana
GRAFANA_PASSWORD=ata-grafana-admin             # Grafana admin password

# Log Level
LOG_LEVEL=DEBUG                                  # Logging level
USE_ENHANCED_LOGGING=true                       # Enable enhanced logging format
```

### Modifying Services

To change service configurations:

1. **Elasticsearch** - Edit `docker-compose.yml` environment section
2. **Grafana Datasources** - Edit `observability/grafana-provisioning/datasources/elasticsearch.yml`
3. **OTEL Collector** - Edit `observability/otel-collector-config.yaml`
4. **Prometheus** - Edit `observability/prometheus.yml`

After changes, restart services:

```bash
docker-compose restart <service_name>
# or
docker-compose down && docker-compose up -d
```

## Troubleshooting

### Elasticsearch Won't Start

```bash
# Check logs
docker-compose logs elasticsearch

# Common issues:
# 1. Max virtual memory too low (Linux)
# Fix: sysctl -w vm.max_map_count=262144

# 2. Port 9200 already in use
# Fix: docker ps | grep 9200
#      docker kill <container_id>
```

### OTEL Collector Connection Errors

```bash
# Verify collector is running
docker-compose ps otel-collector

# Check configuration
docker-compose logs otel-collector

# Test connectivity
curl -v http://localhost:4318/v1/traces

# Verify Elasticsearch connectivity from collector
docker exec ata-otel-collector curl -s http://elasticsearch:9200
```

### Grafana Datasource Issues

1. Go to Grafana: http://localhost:3000/admin/datasources
2. Click "Elasticsearch" datasource
3. Test connection
4. If failed, verify:
   - Elasticsearch is healthy: `docker-compose ps`
   - Password matches: `ELASTIC_PASSWORD` in `.env.local-otel`
   - Click "Save & Test" button after any changes

### No Data Appearing in Dashboards

1. **Verify data is being sent**: Check collector logs
   ```bash
   docker-compose logs otel-collector | grep "Received.*span"
   ```

2. **Verify Elasticsearch has data**:
   ```bash
   curl -u elastic:ata-elastic-password http://localhost:9200/_cat/indices
   ```

3. **Check Kibana**: http://localhost:5601/app/discover to browse raw indices

4. **Restart the pipeline**:
   ```bash
   docker-compose restart otel-collector elasticsearch
   ```

## Stopping Services

```bash
# Stop all services (keep volumes)
docker-compose stop

# Stop and remove containers (keep volumes)
docker-compose down

# Remove everything including data volumes
docker-compose down -v

# Specific service
docker-compose stop elasticsearch
```

## Performance Tuning

### Memory Management

Adjust in `docker-compose.yml`:

```yaml
elasticsearch:
  environment:
    - "ES_JAVA_OPTS=-Xms1g -Xmx1g"  # Increase if you have RAM

memory_limiter:
  processors:
    limit_mib: 1024                   # Increase OTEL collector limit
```

### Retention and Cleanup

```bash
# Delete old indices (keep last 7 days)
curl -X DELETE -u elastic:ata-elastic-password \
  'http://localhost:9200/ata-logs-*' \
  -H 'Content-Type: application/json' \
  -d '{
    "query": {
      "range": {
        "@timestamp": {
          "lt": "now-7d"
        }
      }
    }
  }'
```

## Production Considerations

This local setup provides a development environment. For production:

1. **Use AWS OpenTelemetry Layer** - OTEL is pre-installed on Lambda
2. **Configure AWS X-Ray** - For Lambda-native tracing
3. **Use CloudWatch** - Primary logs destination
4. **Scale Elasticsearch** - Use AWS OpenSearch for production
5. **Enable Security** - SSL/TLS, authentication, VPC isolation
6. **Monitor Costs** - OTEL collector and storage have associated costs

See [AWS Lambda Observability Best Practices](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-observability.html) for production guidance.

## Next Steps

1. **Integrate with ATA**: Update `generic_otel_config.py` to test with OTEL collector
2. **Create Custom Dashboards**: Build Grafana dashboards for ATA metrics
3. **Load Testing**: Send production-like data volumes to test performance
4. **Monitor Lambda**: Test with actual Lambda environment variables

## References

- [OpenTelemetry Documentation](https://opentelemetry.io/docs/)
- [OTEL Collector Configuration](https://opentelemetry.io/docs/collector/configuration/)
- [Elasticsearch Documentation](https://www.elastic.co/guide/en/elasticsearch/reference/8.13/index.html)
- [Grafana Documentation](https://grafana.com/docs/grafana/latest/)
- [Kibana Documentation](https://www.elastic.co/guide/en/kibana/8.13/index.html)
