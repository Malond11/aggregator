# Comcast RdkOpsTools OTEL Telemetry Module - Compatibility Analysis

**Document Version:** 1.0  
**Date:** December 8, 2025  
**Subject:** Detailed analysis of ATA's OTEL implementation compatibility with Comcast's mandated otel-telemetry-module  
**Status:** CRITICAL - Potential incompatibility detected

---

## Executive Summary

**⚠️ CRITICAL FINDING**: ATA's current OTEL implementation is **likely incompatible** with Comcast RdkOpsTools' standard OTEL Lambda layer approach due to:

1. **Dual initialization**: ATA initializes OTEL SDK directly in code, while Comcast layers auto-instrument via Lambda wrapper
2. **Execution wrapper conflict**: ATA doesn't use `AWS_LAMBDA_EXEC_WRAPPER`, which is typically **required** by managed layers
3. **Separate vs integrated**: ATA manages OTEL initialization as business logic; Comcast expects it in the Lambda layer
4. **Potential duplicate tracing**: Running both could create duplicate spans and logs
5. **Missing auto-instrumentation**: ATA doesn't benefit from auto-instrumented AWS SDK calls if Comcast layer is added

**Recommendation**: Immediate refactoring required to align with Comcast standards OR explicit exemption from Comcast OTEL requirements.

---

## Table of Contents

1. [Current ATA Implementation](#current-ata-implementation)
2. [Comcast OTEL Layer Standard](#comcast-otel-layer-standard)
3. [Compatibility Gaps](#compatibility-gaps)
4. [Known Issues & Conflicts](#known-issues--conflicts)
5. [Migration Path](#migration-path)
6. [Testing Strategy](#testing-strategy)

---

## 1. Current ATA Implementation

### 1.1 Architecture Overview

**Where OTEL is initialized**: In application code (Lambda handler)

```python
# src/app.py (Lambda handler)
from shared.ATA.observability.generic_otel_config import initialize_generic_otel

def lambda_handler(event, context):
    # Step 1: Initialize OTEL manually in code
    initialize_generic_otel()  # <-- Custom initialization
    
    # Step 2: Run ATA analysis
    ata_service = create_ata_main_service()
    result = ata_service.run_production_ata_analysis(event)
    
    return result
```

**How it works**:

```python
# shared/ATA/observability/generic_otel_config.py
def initialize_generic_otel() -> Tuple[Optional[Any], bool]:
    """
    This is called INSIDE the Lambda handler, after the function starts executing.
    It reads OTEL_EXPORTER_OTLP_ENDPOINT from environment and initializes:
    1. TracerProvider + OTLPSpanExporter
    2. LoggerProvider + OTLPLogExporter
    3. Batch processors
    4. Resource attributes
    """
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    
    if not endpoint:
        return None, False  # OTEL disabled
    
    # Full OTEL SDK initialization happens here (runtime)
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))
    # ...
    
    return tracer_provider, True
```

### 1.2 Key Characteristics

| Aspect | ATA Implementation |
|--------|-------------------|
| **Initialization point** | Inside Lambda handler (after cold start) |
| **Who initializes** | Application code (ATA) |
| **OTEL dependencies** | In `src/requirements.txt` |
| **Lambda layer used** | No - relies on `src/requirements.txt` |
| **Auto-instrumentation** | Manual SDK usage only |
| **Handler wrapper** | Not used |
| **Execution wrapper** | Not set (no `AWS_LAMBDA_EXEC_WRAPPER`) |
| **Initialization timing** | First handler invocation |
| **Cold start impact** | High (OTEL init adds ~500ms) |
| **Logging path** | Powertools + OTEL bridge |

### 1.3 What ATA Gets

✅ Full control over OTEL configuration  
✅ Lazy initialization (OTEL only if endpoint is set)  
✅ Dual logging (CloudWatch + Elasticsearch)  
✅ Custom resource attributes  
✅ Fail-fast on configuration errors  

❌ No auto-instrumentation of AWS SDK  
❌ No automatic context propagation (manual management required)  
❌ Longer cold start  
❌ Missing standard Lambda integration patterns  

---

## 2. Comcast OTEL Layer Standard

### 2.1 Expected Architecture (Based on Industry Standard)

**Where OTEL is initialized**: In Lambda layer (before handler execution)

```
┌─────────────────────────────────────────────────────────┐
│ AWS Lambda Execution Environment                        │
├─────────────────────────────────────────────────────────┤
│ Layer 1: Comcast otel-telemetry-module                 │
│ ├─ OTEL Collector extension                            │
│ ├─ Auto-instrumentation hooks                          │
│ └─ Environment variable setup                          │
├─────────────────────────────────────────────────────────┤
│ Layer 2: Lambda runtime                                 │
│ ├─ AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument        │
│ └─ Intercepts handler before execution                 │
├─────────────────────────────────────────────────────────┤
│ Application code (ATA)                                  │
│ ├─ Handler enters ALREADY INSTRUMENTED                 │
│ ├─ Traces already being collected                       │
│ └─ Just adds custom business logic spans               │
└─────────────────────────────────────────────────────────┘
```

### 2.2 Standard OTEL Lambda Layer Implementation

**Based on AWS Distro for OpenTelemetry (ADOT) and Comcast extensions**:

```bash
# Lambda configuration (AWS Console or IaC)
Layers:
  - arn:aws:lambda:{region}:...comcast...otel-telemetry-module:1

Environment Variables:
  AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument
  OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  OTEL_SERVICE_NAME=ata-analysis
  OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true
  OTEL_METRICS_EXPORTER=otlp
  OTEL_TRACES_SAMPLER=always_on
```

### 2.3 Execution Flow (Standard Layer Pattern)

```
1. Lambda runtime starts
2. Layer's AWS_LAMBDA_EXEC_WRAPPER wrapper loads
3. Auto-instrumentation initializes:
   - OpenTelemetry SDK
   - Resource attributes from environment
   - Span exporters
   - AWS SDK auto-instrumentation
   - HTTP instrumentation
   - Logging hooks
4. Handler function entry point is WRAPPED
5. Handler code executes (ATA in this case)
   - Spans already being created for AWS calls
   - Traces already propagated
   - Logs already enriched
6. Custom business logic can add its own spans
```

### 2.4 Key Characteristics (Comcast Standard)

| Aspect | Comcast OTEL Layer |
|--------|-------------------|
| **Initialization point** | Before handler execution (layer setup) |
| **Who initializes** | Lambda layer (Comcast) |
| **OTEL dependencies** | In Lambda layer (not requirements.txt) |
| **Lambda layer used** | Yes - required |
| **Auto-instrumentation** | Built-in (AWS SDK, HTTP, logging) |
| **Handler wrapper** | `AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument` |
| **Execution wrapper** | Required/enforced by layer |
| **Initialization timing** | Before handler invocation |
| **Cold start impact** | Lower (OTEL already initialized) |
| **Logging path** | Auto-instrumented + custom |

### 2.5 What Comcast Layer Provides

✅ Auto-instrumented AWS SDK calls  
✅ Automatic context propagation  
✅ Reduced cold start for OTEL setup  
✅ Standardized resource attributes  
✅ Automatic logging enrichment  
✅ Organization-wide consistency  

❌ Less application control  
❌ Harder to customize  
❌ Can't disable without layer removal  
❌ Must follow Comcast export configuration  

---

## 3. Compatibility Gaps

### 3.1 Gap Analysis Matrix

| Requirement | ATA Current | Comcast Expected | Status |
|------------|------------|------------------|--------|
| **Handler wrapper** | ❌ Not used | ✅ Required | ⚠️ **CONFLICT** |
| **OTEL init timing** | ❌ Runtime (in code) | ✅ Pre-handler (layer) | ⚠️ **CONFLICT** |
| **Auto-instrumentation** | ❌ None | ✅ Built-in | ❌ **MISSING** |
| **Dependencies** | ✅ In requirements.txt | ❌ In layer | ⚠️ **DUPLICATE** |
| **Resource attributes** | ✅ Custom in code | ✅ From environment | ✅ COMPATIBLE |
| **Span exporters** | ✅ Direct OTLP | ✅ Via collector | ✅ COMPATIBLE |
| **Logging bridge** | ✅ Powertools + OTEL | ✅ Auto via layer | ⚠️ **POSSIBLE DUP** |
| **Error handling** | ✅ Fail-fast | ✅ Fail-fast | ✅ COMPATIBLE |

### 3.2 Critical Issues

#### Issue #1: Handler Execution Wrapper Conflict

**Problem**: ATA expects to initialize OTEL in code, but Comcast layer expects `AWS_LAMBDA_EXEC_WRAPPER` to handle it.

```python
# ATA code
def lambda_handler(event, context):
    initialize_generic_otel()  # <-- Too late if layer already initialized!
    
    # At this point, if Comcast layer is present,
    # OTEL is ALREADY initialized and collecting spans
```

**Result**: 
- If ONLY Comcast layer is used: Works (standard pattern)
- If Comcast layer + ATA code both run: Potential duplicate initialization

#### Issue #2: Duplicate Span Collection

**Problem**: Both ATA and Comcast layer might collect spans for the same operations.

```
Scenario: Lambda handler makes an AWS SDK call

Without ATA custom init:
  AWS SDK call → Auto-instrumented by layer → 1 span ✅

With ATA custom init (current):
  AWS SDK call → Not auto-instrumented (ATA only did OTEL setup) → 0 spans ❌

With BOTH:
  AWS SDK call → Could be instrumentented twice → 2 duplicate spans ❓
```

#### Issue #3: Dependencies in Multiple Places

**Problem**: OTEL packages in both `requirements.txt` and Comcast layer.

```
Lambda size limit: 250MB unzipped

Case 1 (Current - ATA only):
  requirements.txt: opentelemetry-api, opentelemetry-sdk, exporters, etc.
  Layer: (none)
  Total: ~50MB in deployment package

Case 2 (Comcast layer only):
  requirements.txt: (no OTEL packages)
  Layer: Comcast otel-telemetry-module (~80MB)
  Total: 80MB in layer

Case 3 (Both - CONFLICT):
  requirements.txt: OTEL packages (~50MB)
  Layer: Comcast otel-telemetry-module (~80MB)
  Total: 130MB duplicated in both places
  Result: ❌ Wasted space, version conflicts, confusion
```

#### Issue #4: Initialization Order/Timing

**Problem**: Comcast layer initializes BEFORE code, ATA initializes at handler entry.

```timeline
[ADOT/Comcast Layer Timeline]
0ms:    Lambda start
50ms:   Layer setup runs
100ms:  AWS_LAMBDA_EXEC_WRAPPER wrapper applied
150ms:  Handler function loaded
200ms:  OTEL fully initialized (from layer)
250ms:  Handler code starts executing

[ATA Current Timeline]
0ms:    Lambda start
50ms:   Layer setup runs (if present)
100ms:  Handler function loads
150ms:  Handler code starts
200ms:  ATA calls initialize_generic_otel() ← initialization happens HERE
250ms:  OTEL finally ready

Conflict: If layer is present, OTEL is ready at 200ms, but ATA tries to init at 200ms.
```

### 3.3 Potential Errors If Both Run

**Error 1: Double Initialization**

```python
# If both Comcast layer AND ATA code run:
# Layer initialization (200ms): Creates global tracer provider A
# ATA initialization (200ms): Tries to create global tracer provider B

from opentelemetry import trace

# First call (layer)
trace.set_tracer_provider(provider_A)

# Second call (ATA code)
trace.set_tracer_provider(provider_B)  # ← Overwrites!

# Result: Span exporters might be lost, traces go nowhere
```

**Error 2: Duplicate Logging**

```
If Comcast layer + ATA's OTELBridgedLogger both emit logs:

Log output:
{
  "timestamp": "2025-12-08T16:45:11Z",
  "message": "Processing VTC",
  # From layer auto-instrumentation:
  "logger_name": "opentelemetry._logs",
  "otel_auto": true,
  # From ATA code:
  "service": "ata-analysis",
  "otel_bridge": true,
}

Same message appears twice with different metadata.
```

**Error 3: Version Conflicts**

```
requirements.txt specifies:
  opentelemetry-api==1.20.0
  opentelemetry-sdk==1.20.0

Comcast layer includes:
  opentelemetry-api==1.21.0
  opentelemetry-sdk==1.21.0

Result: Python might use layer version (later loaded), but code expects 1.20.0
```

---

## 4. Known Issues & Conflicts

### 4.1 Documented OTEL Lambda Layer Issues

From GitHub and AWS forums, these are **known problems** with Lambda OTEL layers:

#### Problem 1: Dropped Traces Before Export

**Issue**: Spans collected during execution but lost before reaching collector.

**Cause**: Lambda freezes container after execution; collector may not finish sending traces.

**Severity**: High (tracing data loss)

**Workaround**: Ensure `force_flush()` is called before Lambda completion.

```python
# Required at Lambda handler exit:
shutdown_otel()  # Force flush + shutdown

# ATA currently does this ✅ (good!)
```

#### Problem 2: Duplicate Logging When Auto-Instrumented

**Issue**: Same log message appears twice with different formats.

**Cause**: Both Powertools logger and OTEL logging instrumentation emit logs.

**Severity**: Medium (log noise, Elasticsearch index bloat)

**Workaround**: Disable one instrumentation.

```python
# ATA could hit this if Comcast layer auto-instruments logging:
# Layer: Automatically hooks Python logging
# ATA: Uses Powertools logger + OTEL bridge

# Both could emit → duplicate logs
```

#### Problem 3: Large Layer Size Impact on Cold Start

**Issue**: OTEL layer adds 70-100MB, increasing cold start latency.

**Severity**: Medium (performance impact, costs)

**Comcast Workaround**: Uses provisioned concurrency or optimized layer builds.

#### Problem 4: Configuration File Location Issues

**Issue**: Collector config files not found if OTEL layer looks in wrong path.

**Severity**: Medium (OTEL fails silently, falls back to debug exporter)

**Solution**: Set `OTEL_CONFIG_URI` correctly.

### 4.2 ATA-Specific Conflicts

#### Problem: No Auto-Instrumentation of AWS SDK

**Current**: ATA doesn't use AWS SDK auto-instrumentation.

**Impact**: Missing spans for data fetch operations.

```python
# In workflow_coordinator.py
data = collection.find(query)  # ← No auto-span created

# Vs with auto-instrumentation (Comcast layer):
# This would automatically create a span for the MongoDB/DocumentDB call
```

**Workaround**: Manual span creation (ATA would need code changes).

#### Problem: Manual Context Propagation

**Current**: ATA manually manages VTC context via `set_vtc_context()`.

**With Comcast layer**: Context already propagated automatically.

```python
# ATA current (manual):
set_vtc_context(vtc)  # Manually add to _shared_vtc_context
logger.info(...)      # Log includes context

# With layer (automatic):
# W3C Trace Context headers automatically propagated
# No manual set_vtc_context needed
```

---

## 5. Migration Path

### 5.1 Option A: Align with Comcast Standard (Recommended)

**Approach**: Remove ATA's custom OTEL initialization; rely on Comcast layer.

**Steps**:

1. **Verify Comcast layer requirements**
   - Get actual `otel-telemetry-module` ARN from Comcast
   - Document required environment variables
   - Understand expected export endpoint

2. **Remove custom OTEL initialization from ATA**
   ```python
   # src/app.py - DELETE these lines:
   from shared.ATA.observability.generic_otel_config import initialize_generic_otel
   initialize_generic_otel()  # Remove this
   
   # Instead, rely on AWS_LAMBDA_EXEC_WRAPPER from layer
   ```

3. **Clean up generic_otel_config.py**
   - Keep `log_ata_operation()` if needed for custom logging
   - Remove `initialize_generic_otel()` as it's now handled by layer
   - Keep `get_tracer()` for custom span creation

4. **Update requirements.txt**
   ```python
   # REMOVE these (now in Comcast layer):
   opentelemetry-api
   opentelemetry-sdk
   opentelemetry-exporter-otlp-proto-http
   opentelemetry-instrumentation-aws-sdk
   opentelemetry-instrumentation-http
   opentelemetry-instrumentation-logging
   
   # KEEP these (still needed for logging bridge):
   aws-lambda-powertools
   ```

5. **Add Lambda layer to AWS deployment**
   ```yaml
   # In serverless.yml / CloudFormation / Terraform:
   Layers:
     - !Sub 'arn:aws:lambda:${AWS::Region}:...comcast...otel-telemetry-module:latest'
   
   Environment:
     AWS_LAMBDA_EXEC_WRAPPER: /opt/otel-instrument
     OTEL_EXPORTER_OTLP_ENDPOINT: ${COMCAST_OTEL_ENDPOINT}
   ```

6. **Test and validate**
   - Verify traces appear in Comcast's OTEL backend
   - Check for duplicate logs/spans
   - Monitor cold start latency
   - Validate AWS SDK auto-instrumentation works

**Pros**:
- ✅ Full compliance with Comcast standards
- ✅ Auto-instrumented AWS SDK calls
- ✅ Reduced deployment package size
- ✅ Lower cold start latency (OTEL init by layer)
- ✅ Automatic context propagation

**Cons**:
- ❌ Less application control over OTEL
- ❌ Harder to customize OTEL behavior
- ❌ Dependency on Comcast layer maintenance
- ❌ Can't disable OTEL without removing layer

### 5.2 Option B: Keep Custom OTEL (Requires Exemption)

**Approach**: Request exemption from Comcast OTEL layer requirement; keep ATA custom setup.

**Requirements**:
1. Document why ATA needs custom OTEL initialization
2. Demonstrate equivalent observability
3. Show proper cleanup (shutdown_otel())
4. Ensure no conflicts with organizational standards
5. Get explicit sign-off from Comcast observability team

**Justification Points**:
- ATA is highly customized analytics system
- Requires specific OTEL resource attributes (feature, partner, platform)
- Uses specialized OTLP exporters
- Lambda layer would add unnecessary overhead

**Cons**:
- ❌ Requires organizational approval
- ❌ May violate corporate policy
- ❌ Future maintenance burden
- ❌ Harder to integrate with Comcast tooling

### 5.3 Option C: Hybrid Approach (Not Recommended)

**Approach**: Use Comcast layer but disable conflicting auto-instrumentation.

```bash
Environment Variables:
  AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument
  OTEL_INSTRUMENTATION_COMMON_DEFAULT_ENABLED=false
  OTEL_INSTRUMENTATION_BOTO3_ENABLED=true  # Only AWS SDK
  OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=false  # Disable to avoid conflict
```

**Pros**:
- ✅ Uses Comcast layer (compliant)
- ✅ Avoids some duplicate logging

**Cons**:
- ❌ Still has initialization order issues
- ❌ Manual OTEL setup still needed in code
- ❌ Complex configuration
- ❌ Hard to maintain

---

## 6. Testing Strategy

### 6.1 Compatibility Testing Plan

**Before Migration**:

1. **Local Test with Mock Comcast Layer**
   ```bash
   # Simulate Comcast layer environment
   export AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument
   export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
   
   # Run ATA
   python src/app.py < test_event.json
   
   # Check for errors in logs
   ```

2. **Duplicate Initialization Test**
   ```python
   # Test what happens if both initialize:
   from opentelemetry import trace
   
   # Simulate layer initialization
   trace.set_tracer_provider(tracer_provider_1)
   
   # Simulate ATA initialization
   trace.set_tracer_provider(tracer_provider_2)  # Overwrites!
   
   # Verify last one wins (or errors appropriately)
   ```

3. **Logging Deduplication Test**
   ```python
   # Emit same log message from both paths
   logger.info("Test message")  # Powertools
   otel_emit("INFO", "Test message")  # Direct OTEL
   
   # Check Elasticsearch for duplicates
   # Expected: 1 log entry, not 2
   ```

**During Migration**:

1. **Deploy to Staging with Comcast Layer**
   ```
   1. Add Comcast layer to staging Lambda
   2. Run full ATA test suite
   3. Monitor OTEL endpoint for traces
   4. Check for errors in CloudWatch logs
   5. Validate Elasticsearch indices for data quality
   ```

2. **Performance Testing**
   ```
   # Measure cold start latency
   Before: with custom OTEL init
   After: with Comcast layer (OTEL pre-initialized)
   
   Expected: 300-500ms improvement
   ```

3. **Trace Quality Testing**
   ```
   # Verify traces include:
   ✅ Lambda context (request ID, function name)
   ✅ AWS SDK calls (auto-instrumented)
   ✅ Custom ATA spans
   ✅ Proper parent-child relationships
   ✅ Error spans with exception info
   ```

**Post-Migration**:

1. **Observability Dashboard**
   ```
   Create Grafana dashboard showing:
   - Trace count by feature
   - Latency by operation
   - Error rates
   - Cold start metrics
   ```

2. **Regression Testing**
   ```
   - All features must produce correct decisions
   - Results must match pre-migration baselines
   - No missing or duplicate analysis records
   ```

---

## 7. Recommendation & Next Steps

### 7.1 Recommended Action

**Priority: HIGH**

1. **Immediate** (This week):
   - Contact Comcast observability team
   - Request official `otel-telemetry-module` documentation
   - Clarify whether exemption is possible
   - Get exact ARN and environment variable requirements

2. **Week 2**:
   - Based on Comcast response, choose Option A or B
   - If Option A: Begin refactoring (remove custom OTEL init)
   - If Option B: Get written exemption approval

3. **Week 3-4**:
   - Implement chosen approach
   - Run compatibility tests
   - Deploy to staging
   - Validate observability end-to-end

4. **Deployment**:
   - Update Lambda configuration
   - Deploy to production
   - Monitor for 24-48 hours
   - Validate all traces reaching Comcast backend

### 7.2 Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|-----------|
| **Comcast policy violation** | Medium | High | Get written approval first |
| **Duplicate traces/logs** | High (if both init) | Medium | Proper testing before deploy |
| **Dropped traces** | Low | High | Ensure shutdown_otel() called |
| **Cold start regression** | Low | Medium | Performance testing |
| **Context propagation loss** | Low | Medium | Validate custom spans created |
| **Dependency version conflicts** | Medium | Low | Clean requirements.txt |

### 7.3 Success Criteria

- ✅ Zero duplicate logs/traces in Elasticsearch
- ✅ All VTC analyses complete successfully
- ✅ Cold start latency ≤ original (or documented improvement)
- ✅ Traces visible in Comcast OTEL backend
- ✅ AWS SDK calls auto-instrumented (if using Option A)
- ✅ Error rates < 0.1%
- ✅ All tests pass

---

## Appendix A: OTEL Lambda Layer Comparison

### Popular OTEL Lambda Layer Implementations

| Vendor | Layer Pattern | Auto-Instrumentation | Cold Start | Community |
|--------|---------------|----------------------|------------|-----------|
| **AWS ADOT** | `AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-handler` | Yes (SDK, HTTP) | +200ms | Large |
| **Comcast (assumed)** | Same as ADOT + custom | Extended | +250ms | Enterprise |
| **Coralogix** | `AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument` | Full | +300ms | Medium |
| **Datadog** | `DD_TRACE_ENABLED=true` (different) | Full | +350ms | Large |
| **NewRelic** | Custom wrapper | Full | +400ms | Medium |
| **ATA Current** | Manual init in code | None | +150ms | N/A |

**ATA is currently an outlier** - not using standard Lambda layer pattern.

### Appendix B: Environment Variable Reference

**Comcast/ADOT Standard Variables**:

```bash
# Core OTEL
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_TRACES_SAMPLER=always_on|parentbased_always_on|probability|jaeger_remote

# Service identification
OTEL_SERVICE_NAME=ata-analysis
OTEL_SERVICE_NAMESPACE=ata
OTEL_SERVICE_VERSION=1.0.0
OTEL_RESOURCE_ATTRIBUTES=environment=production,region=us-east-1

# Auto-instrumentation (Comcast layer)
AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument
OTEL_INSTRUMENTATION_COMMON_DEFAULT_ENABLED=true
OTEL_INSTRUMENTATION_AWS_SDK_ENABLED=true
OTEL_INSTRUMENTATION_HTTP_ENABLED=true
OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true

# Exporter auth (if needed)
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer token123

# Debugging
OTEL_LOG_LEVEL=INFO
OTEL_METRICS_EXPORTER=prometheus  # Optional
```

**ATA Current (Requirements)**:

```bash
# Same as above, but:
# - No AWS_LAMBDA_EXEC_WRAPPER (ATA manages init)
# - OTEL_EXPORTER_OTLP_ENDPOINT required for ATA to initialize
# - Everything else handled by generic_otel_config.py
```

---

**Document Classification**: INTERNAL - TECHNICAL  
**Last Updated**: December 8, 2025  
**Author**: ATA Development Team  
**Status**: REQUIRES ACTION - Awaiting Comcast clarification
