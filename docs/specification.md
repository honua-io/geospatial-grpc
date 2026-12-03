---
type: reference
title: "geospatial.v1 protocol specification"
description: "The wire contract: services, messages, enums and the compatibility rules that govern changes to them. The authority when an implementation and a client disagree."
resource: "https://buf.build/honua-io/geospatial-grpc"
tags: [protocol, contract, reference]
---
# Geospatial gRPC Protocol Specification

## Overview

This specification defines standardized gRPC protocols for geospatial data access, mobile field data collection, process execution, data publishing pipelines, map rendering, application building, and deployment. The protocols provide type-safe, high-performance service contracts for spatial feature CRUD, mobile forms, analysis workflow execution, dataset publishing, packaged map composition, application bundle synthesis, and deployment promotion.

Protocol ownership, compatibility, and downstream sync rules are maintained in
[Protocol Ownership and Downstream Sync](proto-ownership.md).

## Design Principles

### 1. Type Safety
- Strong typing prevents integration errors
- Clear data contracts between client and server
- Compile-time validation of protocol usage

### 2. Mobile First
- Optimized for battery life and limited bandwidth
- Device capability awareness (GPS, camera, network)
- Offline-first design with synchronization

### 3. Streaming Support
- Efficient handling of large datasets via streaming
- Real-time collaborative editing
- Progressive loading for improved UX

### 4. Cross-Platform
- Language-agnostic protocol definitions
- Native mobile, web, and desktop support
- Consistent behavior across implementations

## Core Services

### FeatureService

The `FeatureService` provides CRUD operations for geospatial features. It supports:

- **Query Operations**: Spatial and attribute-based filtering
- **Streaming**: Large result sets via server streaming
- **Editing**: Add, update, delete operations with transaction support

#### Key Methods

```protobuf
service FeatureService {
  rpc QueryFeatures(QueryFeaturesRequest) returns (QueryFeaturesResponse);
  rpc QueryFeaturesStream(QueryFeaturesRequest) returns (stream FeaturePage);
  rpc DownloadReplicaPage(DownloadReplicaPageRequest) returns (DownloadReplicaPageResponse);
  rpc ApplyEdits(ApplyEditsRequest) returns (ApplyEditsResponse);
}
```

#### Checkpointed replica downloads

Call `DownloadReplicaPage` with neither token to start a full snapshot of an
eligible layer. Each page contains complete upserts and object-ID tombstones.
The response carries either a continuation page token or a terminal checkpoint.
Send a continuation token on the same layer and as the same caller. Send the
terminal checkpoint to download the next delta. Passing both tokens is invalid.

Apply a page and save its token in one local transaction. A client can replay
the same request after an interrupted transaction. Apply upserts and tombstones
by object ID, and commit a new checkpoint only with the terminal page. For a
fresh snapshot, build a fresh local baseline so rows removed before the snapshot
cannot survive from an older baseline. Snapshot pages can overlap concurrent
edits that subsequently appear in a delta. A delta may repeat an upsert or
include a tombstone for a row the client never received.

A zero page size selects the server default. The server may set a maximum page
size and token retention limits. Only the presence of the continuation token
indicates additional pages. An expired checkpoint or unsupported layer is
reported as `FAILED_PRECONDITION`. An invalid continuation token or invalid page
size is reported as `INVALID_ARGUMENT`.

#### ApplyEdits batch semantics

The transport status describes whether a response exists; row results describe individual writes. Clients MUST inspect both the status and the response's global `error` and row errors. Results retain request order within each operation kind.

| Condition | Transport / response | Writes committed |
| --- | --- | --- |
| Authentication or authorization denied | `UNAUTHENTICATED` / `PERMISSION_DENIED`; no response | None |
| Invalid request, UUID, attribute or geometry detected before execution | `INVALID_ARGUMENT`; no response, for either rollback mode | None |
| Layer cannot accept the requested operation or global-ID mode | `FAILED_PRECONDITION`; no response | None |
| Update/delete target missing or inaccessible during preflight | `NOT_FOUND`; no response, for either rollback mode | None |
| All writes succeed | `OK`; successful row results, no global error | All |
| Writer reports a row failure, rollback disabled | `OK`; successful and failed row results, with row diagnostics | Successful rows |
| Writer reports a row failure, rollback enabled | `OK`; row diagnostics plus global `error` describing rollback | None |
| Transport interrupted after submission | Cancellation, timeout or `UNAVAILABLE`; response may be lost | Unknown to the client |

With `rollback_on_failure = true`, an accepted batch is all-or-nothing. A client MUST NOT interpret a successful row in a rolled-back response as a committed write. Preserve row identities and diagnostics even when surfacing the global error. Clients MUST NOT automatically retry writes without an idempotency key and server deduplication support. A deduplication key identifies one logical request; reusing it for different content is invalid.

The existing `feature_apply_edits_{request,response}.json` fixtures cover success. The missing-target fixtures and certification readback prove whole-batch rejection without writes. These are distinct from writer-time row failures.

#### Global feature identity

`Feature.id` remains the server-assigned signed 64-bit object ID. `Feature.global_id` is a stable UUID for offline synchronization and relationships. UUIDs use the hyphenated `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx` form without braces; input is case-insensitive and responses use lowercase. A layer without a declared global-ID field MUST reject global-ID selectors with `FAILED_PRECONDITION`.

Queries may select `global_ids` instead of `object_ids`; specifying both is `INVALID_ARGUMENT`. Other filters still apply. Unary responses and the first streaming page identify the global-ID field; returned features carry their global IDs independently of the projected attributes. Row and field authorization still apply: hidden or masked global-ID values and their field metadata MUST NOT be exposed, and a global-ID selector MUST NOT bypass those restrictions.

By default updates and deletes continue to use integer IDs. With `use_global_ids = true`, every update supplies `Feature.global_id`, integer update IDs and `deletes` MUST be absent, and deletes use `delete_global_ids`. Outside this mode `delete_global_ids` is invalid. Adds may carry a client-generated global ID in either mode; absent IDs are server-generated. Duplicate global IDs are rejected; a global ID MUST NOT be silently replaced or changed by an update. Edit results return both identities when known. Global-ID selection does not itself provide idempotency.

#### Spatial Reference Handling

All geometry coordinates are assumed to be in the spatial reference specified by the layer's metadata. Clients can request output in a different spatial reference using the `out_sr` parameter, optionally specifying an explicit datum transformation WKID via `QueryFeaturesRequest.datum_transformation_wkid`. `SpatialReference` also supports vertical coordinate reference system identifiers via `vcs_wkid` and `latest_vcs_wkid` (for example, `5773` for EGM96 or `5703` for NAVD88).

`DistanceUnit` supports metric, imperial, surveying, and maritime units including `DISTANCE_UNIT_SURVEY_FEET` (`1200/3937` meters) and `DISTANCE_UNIT_NAUTICAL_MILES` (`1852` meters).

#### Geometry Encoding

Geometries are encoded using structured Protocol Buffer messages rather than WKT or WKB for better type safety and performance:

- `PointGeometry`: Single point with optional Z/M values
- `PolylineGeometry`: One or more paths (LineString/MultiLineString)
- `PolygonGeometry`: Exterior ring plus optional holes
- `MultiPolygonGeometry`: Collection of polygons

For high-density vector paths and rings (`CoordinateSequence`), servers and clients support three additive representations:

1. **Per-vertex `coords`** (`repeated Coordinate coords = 1`): Default backward-compatible representation.
2. **Packed `ordinates`** (`repeated double ordinates = 2`, `uint32 stride = 4`, `bool has_z = 5`, `bool has_m = 6`): Contiguous packed IEEE-754 doubles `[x0, y0, (z0), (m0), x1, y1, ...]` with `stride` (`2` for XY, `3` for XYZ/XYM disambiguated by `has_z`/`has_m`, `4` for XYZM), requested via `QueryFeaturesRequest.use_packed_coordinates = true`.
3. **Quantized delta-encoded `delta_coords`** (`repeated sint64 delta_coords = 3`, `uint32 stride = 4`, `bool has_z = 5`, `bool has_m = 6`): ZigZag-encoded delta integers paired with `CoordinateTransform` (`coordinate_transform` on `QueryFeaturesResponse` or the first `FeaturePage`), where world coordinates decode as `world = accumulated_quantized * scale + translate`.

#### Positional Attribute Values

By default, `Feature.attributes` encodes feature attributes as a `map<string, AttributeValue>`. When `QueryFeaturesRequest.use_positional_attributes = true`, the server populates `Feature.attribute_values` (`repeated AttributeValue`) positionally aligned 1:1 with `QueryFeaturesResponse.fields` (or `FeaturePage.fields` from the first page), eliminating repeated field-name keys across rows.

`fields` declares the returned attributes in layer schema order, not the layer's full schema: every visible field when `out_fields` is empty or `*`, otherwise the visible `out_fields` selection plus the object ID field unless `return_distinct` is set. Positional values align with that declared list, not with the order of `out_fields`.

### FormService

The `FormService` provides mobile data collection capabilities as a modern alternative to OpenRosa XML forms:

- **Dynamic Forms**: Server-defined form schemas
- **Rich Controls**: Location, media, validation, conditional logic
- **Mobile Optimization**: Device-aware form rendering
- **Real-time Collaboration**: Multi-user form editing
- **Workflow and Access Control**: Lifecycle actions plus role/location rules

#### Key Methods

```protobuf
service FormService {
  rpc GetFormDefinition(GetFormDefinitionRequest) returns (GetFormDefinitionResponse);
  rpc SubmitFormData(SubmitFormDataRequest) returns (SubmitFormDataResponse);
  rpc StreamFormUpdates(stream FormUpdateRequest) returns (stream FormUpdateResponse);
  rpc ValidateFormData(ValidateFormDataRequest) returns (ValidateFormDataResponse);
  rpc GetFormMetadata(GetFormMetadataRequest) returns (GetFormMetadataResponse);
}
```

### ProcessService

The `ProcessService` provides typed RPC access to geospatial process execution for analysis workflows. It supports the full execution lifecycle:

- **Plan Validation**: Check a plan for structural and capability issues before execution
- **Dry-Run Estimation**: Estimate cost, duration, artifacts, and side effects without executing
- **Synchronous Execution**: Run a plan and receive the complete result
- **Streaming Execution**: Run a plan and receive progress events as they occur
- **Asynchronous Jobs**: Submit long-running plans as jobs with polling and cancellation

#### Key Methods

```protobuf
service ProcessService {
  rpc ValidatePlan(ValidatePlanRequest) returns (ValidatePlanResponse);
  rpc DryRunPlan(DryRunPlanRequest) returns (DryRunPlanResponse);
  rpc ExecutePlan(ExecutePlanRequest) returns (ExecutePlanResponse);
  rpc ExecutePlanStream(ExecutePlanRequest) returns (stream ExecutionEvent);
  rpc SubmitJob(SubmitJobRequest) returns (SubmitJobResponse);
  rpc GetJob(GetJobRequest) returns (GetJobResponse);
  rpc GetJobResult(GetJobResultRequest) returns (GetJobResultResponse);
  rpc CancelJob(CancelJobRequest) returns (CancelJobResponse);
}
```

#### Execution Plans

An `ExecutionPlan` contains a sequence of typed steps. Each `PlanStep` has a `kind` (e.g., `query_features`, `geoprocess`, `aggregate`, `render_map`, `export`), typed inputs as `map<string, ParameterValue>`, and dependency references to other steps. Steps form a DAG that the platform resolves and executes in order. `ParameterValue` supports scalar, list, and struct branches for generic parameters, plus typed branches for canonical geospatial messages (`SpatialFilter`, `SpatialReference`, `Geometry`, `Extent`, `StatisticDefinition`). Typed branches let standard step kinds reference existing protocol-owned types directly instead of requiring ad-hoc struct encoding.

Standard step kind parameter conventions:

| Step Kind | Parameter Key | Typed Branch |
|-----------|--------------|--------------|
| `query_features` | `spatial_filter` | `spatial_filter_value` (`SpatialFilter`) |
| `query_features` | `out_sr` | `spatial_reference_value` (`SpatialReference`) |
| `query_features` | `out_statistics` | `list_value` of `statistic_value` (`StatisticDefinition`) |
| `query_features` | `object_ids` | `list_value` of `int64_value` |
| `query_features` | `out_fields` | `list_value` of `string_value` |
| `geoprocess` | `input_geometry` | `geometry_value` (`Geometry`) |
| `geoprocess` | `clip_extent` | `extent_value` (`Extent`) |

Pipeline stage kinds follow the same convention. For example, `normalize_crs` uses `spatial_reference_value` for its `target_sr` parameter.

#### Validation Semantics

`ValidatePlan` and `DryRunPlan` are advisory — they let clients check a plan before committing to execution, but they do not produce a server-side validation token. Servers re-validate the plan on `ExecutePlan`, `ExecutePlanStream`, and `SubmitJob` and return `INVALID_ARGUMENT` if the plan is structurally invalid. Clients are encouraged to call `ValidatePlan` or `DryRunPlan` first but are not required to.

#### Dry-Run Semantics

`DryRunPlan` validates the plan and returns a `DryRunResult` with estimated duration, expected artifact sizes, identified side effects (such as external publication), and cost estimates. The response includes the same `valid` and `issues` fields as `ValidatePlan`, so a single call provides both validation and estimation. Dry-run execution must not modify any persistent state. Clients should call `DryRunPlan` before `ExecutePlan` for expensive or destructive operations.

#### Job Lifecycle

Jobs transition through these states: `DRAFT` → `VALIDATED` → `RUNNING` → `COMPLETED` or `FAILED`. Additional states include `AWAITING_CLARIFICATION`, `AWAITING_APPROVAL`, and `CANCELLED`. The `GetJob` RPC returns the current state and `JobProgress` with percentage, current node identifier, and timestamps.

#### Process Results

`ExecutionResult` contains the output of a completed process execution: a `result_id`, the terminal `status` (`JobState`), a human-readable `summary`, any `assumptions` recorded during execution, produced `artifacts` (`ArtifactRef` list), per-step `stage_results`, and a `ProvenanceRecord` with source dataset references and timing.

#### Error Model

`ErrorDetail` is the single canonical application-error type for the protocol. It
is reused (directly or embedded) by every surface that reports a structured
error — execution/streaming terminal events, feature edit failures, and spec
diagnostics — so clients parse one error shape everywhere. Fields 1-3 (`code`,
`message`, `details`) are the canonical core; fields 4-8 carry optional
execution context. It contains:

- `code`: Numeric (`int32`) machine-parseable error code, aligned with
  GeoServices REST error-code semantics where applicable
- `message`: Human-readable error description
- `details`: Optional key-value map for additional machine-readable context
- `category`: Domain classification (validation, authorization, policy, execution, artifact, packaging, deployment)
- `message`: Human-readable error description
- `phase`: Execution phase where the error occurred (e.g., validation, planning, execution)
- `node_id`: Identifies the plan step that produced the error (correlates to `PlanStep.step_id`; see [Node Identifier Convention](#node-identifier-convention))
- `retryability`: How to recover (fix plan, fix data, retry transient error, permanent failure)
- `suggested_action`: Human-readable recovery guidance

### SpecService

The `SpecService` provides Terraform-style plan/apply semantics for canonical
geospatial spec documents:

- **Plan**: Validate a spec and return the DAG, content hashes, and cost estimates without side effects
- **Apply**: Execute the spec as a server-streaming workflow with per-node progress events
- **Cancel**: Cooperatively cancel an in-flight apply run by apply token

#### Key Methods

```protobuf
service SpecService {
  rpc PlanSpec(PlanSpecRequest) returns (PlanSpecResponse);
  rpc ApplySpec(ApplySpecRequest) returns (stream ApplySpecEvent);
  rpc CancelApply(CancelApplyRequest) returns (CancelApplyResponse);
}
```

### PipelineService

The `PipelineService` provides typed RPC access to data publishing pipeline execution. It supports:

- **Pipeline Validation**: Check a pipeline definition for structural and capability issues
- **Dry-Run Estimation**: Estimate the impact of running a pipeline without side effects
- **Synchronous Execution**: Run a pipeline and receive the complete result
- **Streaming Execution**: Run a pipeline and receive stage-by-stage progress events
- **Asynchronous Jobs**: Submit long-running pipelines as jobs with polling and cancellation

#### Key Methods

```protobuf
service PipelineService {
  rpc ValidatePipeline(ValidatePipelineRequest) returns (ValidatePipelineResponse);
  rpc DryRunPipeline(DryRunPipelineRequest) returns (DryRunPipelineResponse);
  rpc ExecutePipeline(ExecutePipelineRequest) returns (ExecutePipelineResponse);
  rpc ExecutePipelineStream(ExecutePipelineRequest) returns (stream PipelineEvent);
  rpc SubmitPipelineJob(SubmitPipelineJobRequest) returns (SubmitPipelineJobResponse);
  rpc GetPipelineJob(GetPipelineJobRequest) returns (GetPipelineJobResponse);
  rpc GetPipelineJobResult(GetPipelineJobResultRequest) returns (GetPipelineJobResultResponse);
  rpc CancelPipelineJob(CancelPipelineJobRequest) returns (CancelPipelineJobResponse);
}
```

#### Pipeline Validation Semantics

`ValidatePipeline` and `DryRunPipeline` are advisory. Servers re-validate the pipeline definition on `ExecutePipeline`, `ExecutePipelineStream`, and `SubmitPipelineJob` and return `INVALID_ARGUMENT` if invalid. Clients are encouraged to validate first but are not required to. `DryRunPipeline` returns the same `valid` and `issues` fields alongside the `DryRunResult`, so a single call provides both validation and estimation.

#### Pipeline Definitions

A `PipelineDefinition` describes a data publishing workflow with a source, transformation stages, target, schema mappings, and quality rules. Standard stage kinds include: `inspect_source`, `infer_schema`, `map_schema`, `normalize_crs`, `clean_records`, `dedupe`, `enrich`, `quality_check`, `publish_service`.

#### Publishing Results

`PipelineResult` contains the output of a completed pipeline execution: a `result_id`, the terminal `status` (`JobState`), a human-readable `summary`, source lineage (source reference, record count, inferred schema, spatial reference, and extent), a quality report (total, valid, invalid, cleaned, and deduplicated record counts with per-rule issues), published service information, produced `artifacts`, per-stage `stage_results`, and a `ProvenanceRecord`.

### RenderService

The `RenderService` provides typed RPC access to map composition and packaging. A non-preview render produces a hydration-ready `MapPackage` — a deterministic, MapLibre-compatible map composition — that downstream runtimes can hydrate without interpretation drift. Preview-only renders return a preview-focused `MapPackage` intended for console/UI previews that is not hydration-ready (see [MapPackage Contract](#mappackage-contract)). It supports:

- **Render Validation**: Check a render spec for structural and capability issues
- **Dry-Run Estimation**: Estimate the cost and artifact footprint of a render without side effects
- **Synchronous Execution**: Run a render and receive the complete `MapPackage`
- **Streaming Execution**: Receive progress and stage events as rendering proceeds
- **Asynchronous Jobs**: Submit long-running renders as jobs with polling and cancellation

#### Key Methods

```protobuf
service RenderService {
  rpc ValidateRender(ValidateRenderRequest) returns (ValidateRenderResponse);
  rpc DryRunRender(DryRunRenderRequest) returns (DryRunRenderResponse);
  rpc ExecuteRender(ExecuteRenderRequest) returns (ExecuteRenderResponse);
  rpc ExecuteRenderStream(ExecuteRenderRequest) returns (stream RenderEvent);
  rpc SubmitRenderJob(SubmitRenderJobRequest) returns (SubmitRenderJobResponse);
  rpc GetRenderJob(GetRenderJobRequest) returns (GetRenderJobResponse);
  rpc GetRenderJobResult(GetRenderJobResultRequest) returns (GetRenderJobResultResponse);
  rpc CancelRenderJob(CancelRenderJobRequest) returns (CancelRenderJobResponse);
}
```

#### Render Specs

A `RenderSpec` describes a map composition: `style_spec` (MapLibre style hints as a typed `ParameterMap`), one or more `LayerBinding` entries (typed source kind, `source_ref`, typed `filter`, typed `style_overrides`), a `target_spatial_reference`, an optional `target_extent`, and a `preview_only` flag. The typed `ParameterValue` branches (`spatial_filter_value`, `spatial_reference_value`, `geometry_value`, `extent_value`) apply here the same way they do to `PlanStep` inputs.

#### Render Validation and Dry-Run Semantics

`ValidateRender` and `DryRunRender` are advisory, matching `ValidatePlan` and `DryRunPlan`. Servers re-validate the render spec on `ExecuteRender`, `ExecuteRenderStream`, and `SubmitRenderJob`. `DryRunRender` returns the validation outcome alongside a `DryRunResult`.

#### Render Results

`RenderResult` contains: `result_id`, terminal `status`, human-readable `summary`, any `assumptions` recorded during execution, the produced `map_package` (a canonical `MapPackage`), produced `artifacts`, per-stage `stage_results`, and a `ProvenanceRecord`. `map_package` is always populated on successful execution. For non-preview renders, the returned `MapPackage` is hydration-ready (`map_artifact` and `style_artifact` are set). When `RenderSpec.preview_only` is true, only `MapPackage.preview_artifact` is guaranteed to be set; the packaged outputs (`map_artifact`, `style_artifact`) MAY be empty and the returned `MapPackage` is not hydration-ready.

#### MapPackage Contract

`MapPackage` is the canonical map composition object shared across services and consumer SDKs:

- `package_id`, `spec_version` — stable identifier and MapPackage contract version (independent of the proto package version)
- `map_artifact`, `style_artifact`, `preview_artifact` — `ArtifactRef` handles for the packaged map bundle, the MapLibre style JSON, and an optional preview
- `spatial_reference`, `extent` — canonical CRS and envelope
- `source_refs` — upstream dataset references for provenance lookups
- `metadata` — free-form display metadata (title, description, attribution)
- `workspace` — typed `WorkspaceRef` (field 11) consistent with `ArtifactRef.workspace` (see [WorkspaceService](#workspaceservice)); field 10 (`workspace_ref`, `string`) is the deprecated legacy handle retained for wire and JSON compatibility

MapLibre style JSON is carried as opaque bytes inside `style_artifact`, not typed proto fields, so MapPackage evolution is decoupled from upstream MapLibre releases.

A `MapPackage` is hydration-ready only when both `map_artifact` and `style_artifact` are set. Preview-focused results from `RenderService` with `RenderSpec.preview_only = true` are the single documented exception: only `preview_artifact` is guaranteed, and such a package must not be treated as hydration-ready. Hydrating consumers operate on non-preview `MapPackage` instances or gate on `map_artifact` and `style_artifact` being populated.

#### Consumer Expectations

- `honua-server-731` packages `MapPackage` outputs without redefining its shape.
- `honua-sdk-js-21` hydrates a MapLibre runtime directly from a non-preview `MapPackage`, keying compatibility on `MapPackage.spec_version`.
- MCP extensions and the operator orchestration host call `ExecuteRender` / `ExecuteRenderStream` without wrapping them in bespoke render shapes.

### BuilderService

The `BuilderService` provides typed RPC access to application bundle synthesis. It produces an `AppPackage` — a deterministic bundle — suitable for direct deployment or for embedding `MapPackage` references. It supports:

- **Build Validation**: Check a build spec for structural and capability issues
- **Dry-Run Estimation**: Estimate the cost and artifact footprint of a build without side effects
- **Synchronous Execution**: Run a build and receive the complete `AppPackage`
- **Streaming Execution**: Receive progress and stage events as the build proceeds
- **Asynchronous Jobs**: Submit long-running builds as jobs with polling and cancellation

#### Key Methods

```protobuf
service BuilderService {
  rpc ValidateBuild(ValidateBuildRequest) returns (ValidateBuildResponse);
  rpc DryRunBuild(DryRunBuildRequest) returns (DryRunBuildResponse);
  rpc ExecuteBuild(ExecuteBuildRequest) returns (ExecuteBuildResponse);
  rpc ExecuteBuildStream(ExecuteBuildRequest) returns (stream BuildEvent);
  rpc SubmitBuildJob(SubmitBuildJobRequest) returns (SubmitBuildJobResponse);
  rpc GetBuildJob(GetBuildJobRequest) returns (GetBuildJobResponse);
  rpc GetBuildJobResult(GetBuildJobResultRequest) returns (GetBuildJobResultResponse);
  rpc CancelBuildJob(CancelBuildJobRequest) returns (CancelBuildJobResponse);
}
```

#### Build Specs

A `BuildSpec` describes an application synthesis request: `template_ref` (app template registry reference), `intent` (typed `ParameterMap` — title, summary, audience, capability flags), one or more `DataBinding` entries for datasets or artifacts (typed source kind, `source_ref`, typed `selection`, role), `map_package_refs` for embedded maps, and `target_platforms` (e.g., `"web"`, `"mobile"`).

#### Build Validation and Dry-Run Semantics

`ValidateBuild` and `DryRunBuild` are advisory. Servers re-validate the build spec on `ExecuteBuild`, `ExecuteBuildStream`, and `SubmitBuildJob`. `DryRunBuild` returns the validation outcome alongside a `DryRunResult`.

#### Build Results

`BuildResult` contains: `result_id`, terminal `status`, human-readable `summary`, `assumptions`, the produced `app_package` (a canonical `AppPackage`), produced `artifacts`, per-stage `stage_results`, and a `ProvenanceRecord`.

#### AppPackage Contract

`AppPackage` is the canonical application bundle object shared across services and consumer SDKs:

- `package_id`, `spec_version` — stable identifier and AppPackage contract version
- `bundle_artifact`, `manifest_artifact` — `ArtifactRef` handles for the built static bundle and the typed manifest (routes, entry points, capabilities)
- `map_package_refs` — identifiers of `MapPackage` instances embedded in the app
- `runtime_config` — typed `ParameterMap` of runtime configuration (feature flags, env bindings)
- `metadata` — free-form display metadata (title, description, icons)
- `workspace` — typed `WorkspaceRef` (field 9) consistent with `ArtifactRef.workspace` (see [WorkspaceService](#workspaceservice)); field 8 (`workspace_ref`, `string`) is the deprecated legacy handle retained for wire and JSON compatibility

#### Consumer Expectations

- `honua-server-731` promotes a `BuildResult.app_package` into a packaged artifact set for deployment.
- `honua-sdk-js-21` can discover embedded `map_package_refs` directly from the `AppPackage` and hydrate each runtime.
- MCP extensions and the operator orchestration host call `ExecuteBuild` / `ExecuteBuildStream` without wrapping them in bespoke build shapes.

### DeploymentService

The `DeploymentService` provides typed RPC access to deployment promotion and lifecycle management. A deployment promotes an `AppPackage`, `MapPackage`, or other deployable `ArtifactRef` to a live target. It supports:

- **Deployment Validation**: Check a deployment spec for structural and capability issues
- **Dry-Run Estimation**: Estimate the cost and impact of a deployment without applying it
- **Synchronous Execution**: Run a deployment and receive the complete result
- **Streaming Execution**: Receive progress and stage events as the deployment proceeds
- **Asynchronous Jobs**: Submit long-running deployments as jobs with polling and cancellation
- **Rollback**: Revert to a prior deployment revision
- **Health Telemetry**: Point-in-time snapshots and continuous streaming

#### Key Methods

```protobuf
service DeploymentService {
  rpc ValidateDeployment(ValidateDeploymentRequest) returns (ValidateDeploymentResponse);
  rpc DryRunDeployment(DryRunDeploymentRequest) returns (DryRunDeploymentResponse);
  rpc ExecuteDeployment(ExecuteDeploymentRequest) returns (ExecuteDeploymentResponse);
  rpc ExecuteDeploymentStream(ExecuteDeploymentRequest) returns (stream DeploymentEvent);
  rpc SubmitDeploymentJob(SubmitDeploymentJobRequest) returns (SubmitDeploymentJobResponse);
  rpc GetDeploymentJob(GetDeploymentJobRequest) returns (GetDeploymentJobResponse);
  rpc GetDeploymentJobResult(GetDeploymentJobResultRequest) returns (GetDeploymentJobResultResponse);
  rpc CancelDeploymentJob(CancelDeploymentJobRequest) returns (CancelDeploymentJobResponse);
  rpc RollbackDeployment(RollbackDeploymentRequest) returns (RollbackDeploymentResponse);
  rpc GetDeploymentHealth(GetDeploymentHealthRequest) returns (GetDeploymentHealthResponse);
  rpc StreamDeploymentHealth(StreamDeploymentHealthRequest) returns (stream DeploymentHealthEvent);
}
```

#### Deployment Specs

A `DeploymentSpec` captures the desired state of a running deployment: `deployment_id`, `spec_version`, a `package_ref` oneof (`AppPackage`, `MapPackage`, or `ArtifactRef` — which handles `SERVICE_DEFINITION` and other deployable artifact classes), a `DeploymentTarget` (logical target with `environment` and `region`; cloud backend specifics are intentionally out of scope), a `DeploymentStrategy` (`IMMEDIATE`, `BLUE_GREEN`, `CANARY`, `ROLLING`), one or more `HealthCheck` probes, a `RollbackPolicy`, and a typed `workspace` (field 11, `WorkspaceRef`) consistent with `ArtifactRef.workspace` (matching the convention on `MapPackage` and `AppPackage`). Field 10 (`workspace_ref`, `string`) is the deprecated legacy handle retained for wire and JSON compatibility.

Every deployment request also carries a `DeploymentOperationMode` (`CREATE`, `UPDATE`, `REDEPLOY`) so the server can decide whether the spec represents a fresh deployment or an update.

#### Deployment Validation and Dry-Run Semantics

`ValidateDeployment` and `DryRunDeployment` are advisory. Servers re-validate the deployment spec on `ExecuteDeployment`, `ExecuteDeploymentStream`, and `SubmitDeploymentJob`. `DryRunDeployment` returns the validation outcome alongside a `DryRunResult`. `RollbackDeployment` does not re-validate a deployment spec (it does not carry one); instead, servers validate rollback-specific request fields — `INVALID_ARGUMENT` for malformed input (e.g., missing `deployment_id`), `NOT_FOUND` for an unknown `deployment_id` or `target_revision`, and `FAILED_PRECONDITION` if the deployment is not in a state that permits rollback.

#### Deployment Results

`DeploymentResult` contains: `result_id`, terminal `status`, human-readable `summary`, `assumptions`, `deployment_id`, a server-assigned `revision` tag, one or more `DeploymentEndpoint` entries, the committed `spec`, produced `artifacts` (service descriptors, manifests), per-stage `stage_results`, and a `ProvenanceRecord`.

#### Rollback

`RollbackDeployment` reverts a deployment to a prior revision. When `target_revision` is empty, the server selects the immediately prior successful revision. The response follows the same `outcome` oneof pattern as `ExecuteDeployment`: gRPC status is `OK` and the response carries either a `DeploymentResult` or an `ErrorDetail`.

#### Health Telemetry

- `GetDeploymentHealth` returns a point-in-time health snapshot: overall `DeploymentHealthStatus` (`HEALTHY`, `DEGRADED`, `UNHEALTHY`, `UNKNOWN`), `HealthCheckResult` entries, and an `observed_at` timestamp.
- `StreamDeploymentHealth` streams `DeploymentHealthEvent` messages continuously. Unlike the execution streams (`ExecuteDeploymentStream`, `ExecuteRenderStream`, `ExecutePlanStream`), it is not subject to the terminal in-band `ErrorDetail` contract: `DeploymentHealthEvent` carries observed health only, and terminal failures surface as non-OK gRPC status codes. Servers MAY terminate the stream with `DEADLINE_EXCEEDED` after a documented idle window; clients reconnect to resume telemetry.

#### Consumer Expectations

- `honua-server-732` runs `DeploymentJob` workflows against this contract without redefining deployment or health shapes.
- `honua-sdk-js-21` surfaces deployment state and health using `DeploymentResult`, `DeploymentEndpoint`, and `DeploymentHealthEvent` directly.
- MCP extensions (`honua-server-728`, `honua-server-738`) and the operator orchestration host compose multi-service promotion flows — render → build → deploy — without redefining intermediate shapes.

### WorkspaceService

The `WorkspaceService` provides typed RPC access to the server-owned workspace lifecycle. Every operator service — `ProcessService`, `PipelineService`, `RenderService`, `BuilderService`, `DeploymentService`, `ArtifactService` — exchanges the same canonical `WorkspaceRef` handle that this service creates and manages. `honua-server-725` implements the storage lifecycle behind this surface. It supports:

- **Creation and Open**: Create a workspace or acquire an authenticated handle at a specific revision
- **Discovery**: Get and list workspaces with lifecycle, promotion, and label filters
- **Update**: Apply caller-mutable configuration (quota, labels, metadata) without rewriting lifecycle-owned retention/expiry state
- **Promotion**: Long-running promotion between `PromotionStage` tiers with streaming events
- **Retention and Release**: Rebind retention policy or release the workspace subject to policy floors
- **Quota Inspection**: Point-in-time quota usage snapshots

#### Key Methods

```protobuf
service WorkspaceService {
  rpc CreateWorkspace(CreateWorkspaceRequest) returns (CreateWorkspaceResponse);
  rpc OpenWorkspace(OpenWorkspaceRequest) returns (OpenWorkspaceResponse);
  rpc GetWorkspace(GetWorkspaceRequest) returns (GetWorkspaceResponse);
  rpc ListWorkspaces(ListWorkspacesRequest) returns (ListWorkspacesResponse);
  rpc UpdateWorkspace(UpdateWorkspaceRequest) returns (UpdateWorkspaceResponse);
  rpc PromoteWorkspace(PromoteWorkspaceRequest) returns (stream WorkspaceEvent);
  rpc RetainWorkspace(RetainWorkspaceRequest) returns (stream WorkspaceEvent);
  rpc ReleaseWorkspace(ReleaseWorkspaceRequest) returns (stream WorkspaceEvent);
  rpc GetQuotaUsage(GetQuotaUsageRequest) returns (GetQuotaUsageResponse);
}
```

#### Workspace Lifecycle

A `Workspace` carries a typed `WorkspaceLifecycle` (`DRAFT`, `ACTIVE`, `PROMOTED`, `RETAINED`, `RELEASED`, `EXPIRED`) and a `PromotionStage` (`DRAFT`, `REVIEW`, `STAGING`, `PRODUCTION`, `ARCHIVED`). Lifecycle reflects the workspace's state within the server's storage backend; promotion reflects the environment tier it has been published to. Lifecycle and promotion are server-managed — callers request transitions via `PromoteWorkspace` / `RetainWorkspace` / `ReleaseWorkspace` rather than writing them on `UpdateWorkspace`.

`CreateWorkspace` may seed `quota`, `default_retention`, `labels`, and `metadata`. After creation, `UpdateWorkspace` is intentionally narrower: it updates `quota`, `labels`, and `metadata` only. Servers reject attempts to mutate lifecycle-managed fields such as `default_retention`, `usage`, or `expires_at` on `UpdateWorkspace`; `desired.ref.workspace_revision`, when provided, is used only as an optimistic-concurrency precondition. Retention binding (`default_retention`) and the observed `expires_at` value change through `PromoteWorkspace`, `RetainWorkspace`, and `ReleaseWorkspace` so per-artifact retention evaluation stays observable and expiry changes have one lifecycle owner.

#### WorkspaceRef Contract

`WorkspaceRef` is the canonical cross-service handle:

- `workspace_id` — stable identifier
- `workspace_revision` — monotonic tag for drift detection without fetching the full resource
- `scope_token` — opaque tenancy/authorization token owned by `honua-server-733`. This contract does not interpret the value; servers evaluate scope against request metadata.

`ArtifactRef.workspace`, `ExecutionContext.workspace`, `MapPackage.workspace`, `AppPackage.workspace`, and `DeploymentSpec.workspace` all carry the same `WorkspaceRef` type — consumers bind through one canonical handle across the entire operator surface. Each of those messages also exposes a deprecated legacy string handle (`workspace_ref` on `ArtifactRef`, `MapPackage`, `AppPackage`, and `DeploymentSpec`; `workspace_id` on `ExecutionContext`) retained for wire and JSON compatibility with prior v1 releases. New producers SHOULD populate only the typed `WorkspaceRef` field; when both are present they MUST identify the same workspace and the typed field is authoritative. See [Workspace Identity Precedence](#workspace-identity-precedence) for the equality rule when a resource handle and `ExecutionContext.workspace` appear in the same request.

#### Promotion, Retention, and Release Semantics

- `PromoteWorkspace` is long-running because the server may move bytes between lifecycle tiers. Events stream per-stage `JobProgress` updates and per-artifact `StageResult` entries (with `node_id` carrying a server-chosen stage identifier such as a per-artifact evaluation key), terminating in either a final `Workspace` result or a terminal `ErrorDetail`.
- `RetainWorkspace` and `ReleaseWorkspace` use the same streaming shape so consumers can observe per-artifact retention evaluations as retention bindings are rebound or released.
- `ReleaseWorkspace` honors the bound retention policy floor (`min_retention_seconds`), `immutable_after_publish`, and `legal_hold` bindings regardless of `force`. `force` waives non-retention preconditions only.

#### Quota Inspection

`GetQuotaUsage` returns the current `QuotaSpec` (max bytes, max artifacts, soft/hard TTL) and the most recent observed `QuotaUsage` (used vs. available bytes and artifacts). Snapshots are point-in-time — consumers that need continuous telemetry poll this RPC rather than subscribing to a stream.

#### Consumer Expectations

- `honua-server-725` implements `WorkspaceService` over its storage lifecycle without redefining workspace/lifecycle shapes.
- `honua-server-730/731/732` call `OpenWorkspace` to capture a specific `workspace_revision` before binding artifacts for packaging, publishing, or deployment.
- `honua-sdk-js-21`, MCP resource adapters, and the operator orchestration host reference workspaces through the typed `WorkspaceRef` exclusively.

### ArtifactService

The `ArtifactService` provides typed RPC access to the server-owned artifact lifecycle: publish, read, inspect, list, retain, release, and retention policy resolution. The canonical typed `ArtifactRef` and `MaterializationState` returned by every RPC are the same surface every operator service exchanges. It supports:

- **Publish**: Client-streaming upload terminated by a single `PublishArtifactResponse`
- **Read**: Server-streaming download with resumable byte-range reads
- **Inspect**: Retrieve the artifact resource and the most recent materialization snapshot
- **List**: Workspace-, class-, producer-, and label-filtered paginated listing
- **Retention and Release**: Rebind retention or release subject to policy floors and legal hold
- **Retention Policies**: Get and list `RetentionPolicy` resources

#### Key Methods

```protobuf
service ArtifactService {
  rpc PublishArtifact(stream PublishArtifactRequest) returns (PublishArtifactResponse);
  rpc ReadArtifact(ReadArtifactRequest) returns (stream ReadArtifactEvent);
  rpc GetArtifact(GetArtifactRequest) returns (GetArtifactResponse);
  rpc InspectArtifact(InspectArtifactRequest) returns (InspectArtifactResponse);
  rpc ListArtifacts(ListArtifactsRequest) returns (ListArtifactsResponse);
  rpc RetainArtifact(RetainArtifactRequest) returns (RetainArtifactResponse);
  rpc ReleaseArtifact(ReleaseArtifactRequest) returns (ReleaseArtifactResponse);
  rpc GetRetentionPolicy(GetRetentionPolicyRequest) returns (GetRetentionPolicyResponse);
  rpc ListRetentionPolicies(ListRetentionPoliciesRequest) returns (ListRetentionPoliciesResponse);
}
```

#### Publish Streaming Semantics

`PublishArtifact` is client-streaming. The first message on the stream MUST carry an `ArtifactHeader` declaring the owning `WorkspaceRef`, target `ArtifactClass`, desired `RetentionPolicyRef`, optional declared size/hash, `producer_ref`, and an `ExecutionContext`. Every subsequent message carries an `ArtifactChunk`. The server terminates with a single `PublishArtifactResponse` whose `outcome` oneof carries either the resulting `Artifact` or a terminal `ErrorDetail`. Chunk size is server-chosen; implementations should stay at or below 1 MiB to align with gRPC-Web and SDK defaults.

#### Read Streaming Semantics

`ReadArtifact` is server-streaming. Requests carry an `ArtifactRef`, an `offset_bytes` for resumable transfer, and a `max_bytes` ceiling (0 streams to end-of-artifact). Servers stream `ReadArtifactEvent` messages wrapping either an `ArtifactChunk` (with `last=true` on the final chunk on success) or a terminal `ErrorDetail`. This wrapper matches the event oneof pattern used by `ExecutionEvent`, `PipelineEvent`, `RenderEvent`, `BuildEvent`, and `DeploymentEvent`.

#### Artifact Resource

`Artifact` is the full resource returned by `GetArtifact` / `InspectArtifact` / `ListArtifacts`. It carries the typed `ArtifactRef`, `size_bytes`, `content_type`, a content-addressable `content_hash` (algorithm-prefixed, e.g., `"sha256:..."`), `published_at` / `materialized_at` / `expires_at` timestamps, a `ProvenanceRecord` (reusing the canonical type from `execution_types.proto`), and `inputs` — upstream `ArtifactRef` entries that contributed to production. Cross-service references should carry `ArtifactRef` rather than the full resource.

#### ArtifactRef Contract

`ArtifactRef` is the canonical cross-service handle for produced bytes:

- `artifact_id`, `artifact_class`, `artifact_version`, `producer_ref` — stable identity, type, version, and producer lineage
- `workspace` — typed `WorkspaceRef` (field 8), authoritative over deprecated `workspace_ref` (field 5)
- `retention` — typed `RetentionPolicyRef` (field 9), authoritative over deprecated `retention_policy_ref` (field 6)
- `materialization` — typed `MaterializationState` (field 10), authoritative over deprecated `materialization_state` (field 7)

New producers SHOULD populate only the typed fields on new writes. Consumers that need semantic artifact state fetch the full `Artifact` resource via `GetArtifact` / `InspectArtifact`; cross-service messages continue to pass the lightweight `ArtifactRef`.

#### Retention Semantics

`RetentionPolicy` captures the canonical retention fields: `min_retention_seconds` (floor — servers MUST NOT release bound artifacts before this elapses), `max_retention_seconds` (ceiling — 0 means no ceiling), `immutable_after_publish`, `legal_hold`, and server-owned `labels` for implementation-specific extensions (`honua-server-725` populates implementation details there without polluting the canonical shape). `RetainArtifact` rebinds policy and optionally pins `retain_until`; `ReleaseArtifact` honors the policy floor, immutability, and legal hold regardless of `force`.

#### RetentionPolicyRef Contract

`RetentionPolicyRef` is the lightweight retention handle carried on `Workspace.default_retention`, `ArtifactHeader.retention`, `ArtifactRef.retention`, `PromoteWorkspaceRequest.target_retention`, `RetainWorkspaceRequest.retention`, and `RetainArtifactRequest.retention`. It contains `retention_policy_id` plus `retention_policy_revision` for drift detection; call `GetRetentionPolicy` when the resolved floor, ceiling, immutability, or legal-hold semantics are needed.

#### Materialization State

`MaterializationState` is a typed enum with `UNSPECIFIED`, `PENDING`, `MATERIALIZING`, `MATERIALIZED`, `EXPIRED`, and `FAILED`. It is carried on `ArtifactRef.materialization` (field 10) and on `InspectArtifactResponse.materialization_state`. `InspectArtifact` returns both the `Artifact` resource and the most recent observed materialization snapshot (`materialization_state`, `observed_size_bytes`, `observed_content_hash`, `observed_at`) so consumers can poll for materialization progress without streaming bytes. The legacy `ArtifactRef.materialization_state` (field 7, `string`) is deprecated and kept for wire and JSON compatibility only.

#### Listing and Inspection Guidance

Prefer `InspectArtifact` when callers need readiness, observed size, or content hash without paying to stream bytes; use `ReadArtifact` only when the artifact body is required. `ListArtifactsRequest.workspace` is optional: when unset, the server lists artifacts across every workspace visible to the caller; when set, that filter is the authoritative workspace selector over `ExecutionContext.workspace`.

#### Consumer Expectations

- `honua-server-725` implements `ArtifactService` over its storage backend.
- `honua-server-730/731/732` call `PublishArtifact` and `RetainArtifact` to bind produced packaging/deployment outputs to retention policies.
- `honua-sdk-js-21` and MCP resource adapters use `ReadArtifact` with `offset_bytes` for resumable downloads of multi-GB artifacts.
- The operator orchestration host calls `InspectArtifact` to poll materialization without buffering bytes.

#### Shared Execution Infrastructure

`ProcessService`, `PipelineService`, `RenderService`, `BuilderService`, `DeploymentService`, `WorkspaceService`, and `ArtifactService` share types defined in `execution_types.proto` and `workspace_artifact_types.proto`:

- **Job lifecycle**: `JobState`, `StageState` enums and `JobProgress` messages (`execution_types.proto`)
- **Error model**: `ErrorDetail` with `ErrorCategory` and `Retryability` classifications (`execution_types.proto`); `ERROR_CATEGORY_ARTIFACT` covers artifact-lifecycle failures, `ERROR_CATEGORY_AUTHORIZATION` and `ERROR_CATEGORY_POLICY` cover honua-server-733 scope rejections
- **Artifacts**: `ArtifactRef` with typed `workspace` (field 8, `WorkspaceRef`), `retention` (field 9, `RetentionPolicyRef`), and `materialization` (field 10, `MaterializationState`) (`execution_types.proto`). Fields 5–7 (`workspace_ref`, `retention_policy_ref`, `materialization_state` — all `string`) are deprecated legacy handles retained for wire and JSON compatibility with prior v1 releases; producers SHOULD populate only the typed fields on new writes, and when both the deprecated and typed variants are set they MUST identify the same underlying entity.
- **Workspaces and retention**: `WorkspaceRef`, `RetentionPolicyRef`, `WorkspaceLifecycle`, `PromotionStage`, `MaterializationState`, `QuotaSpec`, `QuotaUsage`, `RetentionPolicy`, `Workspace` (`workspace_artifact_types.proto`)
- **Dry-run**: `DryRunResult` with estimated artifacts, side effects, and cost (`execution_types.proto`)
- **Provenance**: `ProvenanceRecord` with source datasets, assumptions, and timing (`execution_types.proto`)
- **Parameters**: `ParameterValue` (scalar/list/struct/typed geospatial) for step inputs and stage config (`execution_types.proto`)

##### Job-Control Message Duplication (Deliberate for v1)

The five operator services (`ProcessService`, `PipelineService`, `RenderService`, `BuilderService`, `DeploymentService`) share an identical validate / dry-run / submit / poll / cancel lifecycle. All of the *payload-bearing* lifecycle types are already factored into `execution_types.proto` (see the list above), so each service's per-service request/response messages are thin shells around those shared types.

What remains duplicated is the payload-free control plane: each service declares its own `Validate*Response`, `DryRun*Response`, `Submit*JobResponse`, `Get*JobRequest`/`Get*JobResponse`, `Get*JobResultRequest`, and `Cancel*JobRequest`/`Cancel*JobResponse`, all structurally identical and carrying only a job id and/or `JobState`/`JobProgress`.

This duplication is retained **deliberately** for `geospatial.v1`. These messages are the request/response types of already-published RPCs, and the breaking-change gate (`buf breaking`, `WIRE_JSON` ruleset — see [Versioning](#versioning) and `buf.yaml`) treats changing an RPC's request or response **type** as a breaking change even when the replacement message is byte-identical on the wire. Collapsing the duplicates onto shared messages (for example a single `GetJobRequest`/`GetJobResponse`/`CancelJobRequest` reused across services) therefore cannot land additively under the v1 contract. It is tracked as a deliberate, coordinated change for the next major version (`geospatial/v2`), where the per-service control-plane messages are to be replaced by shared lifecycle messages in `execution_types.proto`. New execution services SHOULD reuse the shared payload types and keep their control-plane messages structurally aligned with the existing five so the v2 consolidation is mechanical.

##### SpecService Divergence (Deliberate)

[`SpecService`](#specservice) models Terraform-style declarative plan/apply over a canonical spec DAG rather than imperative job execution. It **shares** the error model — `SpecDiagnostic` embeds the shared `ErrorDetail` and `Severity` (converged during the pre-v1 wire-contract finalization), keeping only a spec-specific `remedy` hint — but intentionally diverges from the rest of the shared execution surface on three axes: it addresses a whole apply run by `apply_token` (not a per-job `job_id`); its `SpecCostEstimate`/`SpecCostActual` are per-DAG-node, not the whole-plan `DryRunResult`; and `CanonicalSpecNode` inputs are already-canonicalized, content-hashed string maps rather than live typed `ParameterValue`s. These remaining divergences are deliberate, not accidental duplication; any future unification is a deliberate, versioned contract change. The rationale is recorded inline in `spec_service.proto`.

#### Canonical Packaging Types

`MapPackage`, `AppPackage`, and `DeploymentSpec` are shared across services and are defined in `packaging_types.proto`. They are shape contracts only — artifact materialization rules (where bytes live, retention, immutability guarantees) are owned by [`WorkspaceService`](#workspaceservice) and [`ArtifactService`](#artifactservice) and bind through the typed `WorkspaceRef` / `ArtifactRef` handles carried on these shapes. Deployment health surface types (`DeploymentTarget`, `DeploymentStrategy`, `HealthCheck`, `HealthCheckResult`, `RollbackPolicy`, `DeploymentEndpoint`, `DeploymentHealthStatus`) also live in `packaging_types.proto` so they can be reused without importing service definitions.

#### Execution Context

`ExecutePlanRequest`, `ExecutePipelineRequest`, `ExecuteRenderRequest`, `ExecuteBuildRequest`, and `ExecuteDeploymentRequest` — and the `WorkspaceService` and `ArtifactService` lifecycle RPCs, covering both mutating calls (e.g., `CreateWorkspace`, `PromoteWorkspace`, `RetainWorkspace`, `ReleaseWorkspace`, `PublishArtifact`, `RetainArtifact`, `ReleaseArtifact`) and non-mutating read/list calls (`OpenWorkspace`, `GetWorkspace`, `ListWorkspaces`, `GetQuotaUsage`, `GetArtifact`, `InspectArtifact`, `ListArtifacts`, `GetRetentionPolicy`, `ListRetentionPolicies`) — accept an optional `ExecutionContext`:

- `workspace`: Typed `WorkspaceRef` (field 4) carried with requests that need workspace context. When the request already provides a resource-scoped or filter-scoped workspace handle, that handle is authoritative. On list RPCs without an active workspace selector (`ListWorkspacesRequest`, `ListRetentionPoliciesRequest`, or `ListArtifactsRequest` when `workspace` is unset), `context.workspace` is informational only and does not implicitly narrow results. Servers evaluate `honua-server-733` execution scope from the authoritative handle, when present, together with caller request metadata; no parallel scope primitives appear in the proto surface.
- `workspace_id`: Deprecated legacy string (field 1) retained for wire and JSON compatibility with prior v1 releases. New producers SHOULD populate only the typed `workspace` handle; when both are set they MUST identify the same workspace and the typed field is authoritative. Removal target: v2.
- `timeout_seconds`: Server-enforced execution deadline. If the timeout is reached, the server reports it as an execution-phase error via `ErrorDetail` (see [Execution Errors](#execution-errors)).
- `metadata`: Arbitrary key-value pairs forwarded to the execution environment (e.g., correlation IDs, caller tags).

##### Workspace Identity Precedence

When a request already carries a workspace handle on a resource field — `ArtifactRef.workspace` (e.g., `GetArtifactRequest.ref`, `ReadArtifactRequest.ref`, `InspectArtifactRequest.ref`, `RetainArtifactRequest.ref`, `ReleaseArtifactRequest.ref`), `ArtifactHeader.workspace` on `PublishArtifact`, `WorkspaceRef ref` on `WorkspaceService` requests, `DeploymentSpec.workspace` on deployment requests (`ExecuteDeploymentRequest`, `SubmitDeploymentJobRequest`), or the `ListArtifactsRequest.workspace` filter when set — that resource-scoped or filter handle is authoritative. `ExecutionContext.workspace`, when also populated, MUST identify the same workspace (at minimum `workspace_id`; servers SHOULD also reject mismatched `scope_token` or `workspace_revision`). Servers return `INVALID_ARGUMENT` on mismatch. Callers that already carry workspace identity on the resource or filter handle MAY leave `ExecutionContext.workspace` unset.

`ValidateDeploymentRequest` and `DryRunDeploymentRequest` carry no `ExecutionContext`; they resolve workspace solely from `spec.workspace`. `ListArtifactsRequest`, `ListWorkspacesRequest`, and `ListRetentionPoliciesRequest` also accept `ExecutionContext` for scope, quota, and metadata propagation; when their own filter surface does not carry an active workspace handle (`ListWorkspacesRequest`, `ListRetentionPoliciesRequest`, or `ListArtifactsRequest` when `workspace` is unset), `context.workspace` is informational only and servers evaluate caller scope from request metadata.

#### Node Identifier Convention

Shared messages (`StageResult`, `PlanValidationIssue`, `ErrorDetail`) use a `node_id` field and `JobProgress` uses a `current_node_id` field to identify the plan node where an event, result, or issue originated. For `ProcessService`, the value correlates to `PlanStep.step_id`. For `PipelineService`, it correlates to `PipelineStage.stage_id`. For `RenderService`, `BuilderService`, and `DeploymentService`, the value correlates to an internal stage identifier chosen by the server (e.g., render stage, build phase, deployment step). Implementations must populate these fields with the identifier from the corresponding service-specific definition.

## Data Types

### Common Types

#### AttributeValue

Represents typed attribute values with explicit null handling:

```protobuf
message AttributeValue {
  oneof value {
    string string_value = 1;
    int32 int32_value = 2;
    int64 int64_value = 3;
    double double_value = 4;
    float float_value = 5;
    bool bool_value = 6;
    int64 datetime_value = 7; // UTC milliseconds since epoch
    bytes bytes_value = 8;
    NullValue null_value = 9;
    string date_value = 10;
    string time_value = 11;
    string timestamp_offset_value = 12;
    string decimal_value = 13;
    string json_value = 14;
  }
}
```

These additive cases preserve values that cannot be represented by the legacy UTC-millisecond or binary floating-point cases:

| Case / field type | Wire value and validation |
| --- | --- |
| `date_value` / `DATE` | Gregorian `YYYY-MM-DD`, years 0001–9999, without a time or zone |
| `time_value` / `TIME` | `HH:mm:ss` with optional 1–7 fractional digits; 00:00:00 through 23:59:59.9999999, without a date or zone |
| `timestamp_offset_value` / `TIMESTAMP_OFFSET` | RFC 3339 date/time with required `Z` or `±HH:mm` offset, optional 1–7 fractional digits; offset within ±14:00, preserving local time, precision and offset |
| `decimal_value` / `DECIMAL` | Exact text matching `-?(0|[1-9][0-9]*)(\.[0-9]+)?`; no exponent, grouping, plus sign, NaN or infinity; scale and trailing zeros are preserved |
| `json_value` / `JSON` | Exactly one JSON value (RFC 8259) as UTF-8 text: object, array, string, number, `true`, `false` or `null`. A JSON string keeps its quotes in the field text, so the field holding the six characters `"text"` is a string and the field holding `[]` is an array, while the field holding `"[]"` is a string; the JSON `null` literal is a stored JSON null, unlike `null_value`, which means the attribute itself is null. Text that is not exactly one valid JSON value fails request validation |

The legacy `datetime_value` remains UTC epoch milliseconds. Implementations MUST NOT coerce offset timestamps to it or decimals to `double_value`. Missing attributes mean unspecified; `null_value` means explicitly null, subject to schema nullability. Invalid lexical values fail request validation before writes. Numeric precision/range constraints declared by the target storage still apply and must be reported rather than rounded silently. If a storage mapping cannot preserve the declared type semantics, including an offset timestamp's original offset, the server MUST reject the unsupported mapping with `FAILED_PRECONDITION` before writes rather than silently normalizing it.

`json_value` is additive, so it reaches older clients as an unknown field: a binary client built before it sees the `AttributeValue` oneof as unset, and a ProtoJSON client rejects `jsonValue` unless it ignores unknown fields. During a rollout, servers accept `json_value` and the legacy `string_value` on writes to `JSON` fields, and switch reads from `string_value` to `json_value` only once their clients read the new case.

#### SpatialReference

Identifies horizontal and optional vertical coordinate systems using WKIDs or WKT:

```protobuf
message SpatialReference {
  int32 wkid = 1;            // Well-known ID (EPSG code)
  int32 latest_wkid = 2;     // Latest EPSG code for this CRS
  string wkt = 3;            // Well-Known Text definition
  int32 vcs_wkid = 4;        // Vertical coordinate system WKID (e.g. 5773 EGM96, 5703 NAVD88)
  int32 latest_vcs_wkid = 5; // Latest vertical coordinate system WKID
}
```

### Spatial Types

All spatial types support optional Z (elevation) and M (measure) coordinates for 3D and linear referencing use cases.

#### Coordinate Systems

The protocol supports arbitrary coordinate systems via EPSG codes and WKT definitions. Common systems include:

- **WGS 84 Geographic** (EPSG:4326) - GPS coordinates
- **Web Mercator** (EPSG:3857) - Web mapping
- **State Plane** (EPSG:26xx) - US surveying
- **UTM Zones** (EPSG:32xxx) - Global metric

### Form Types

#### Control Types

The form system supports rich control types optimized for mobile data collection:

- **TextInputControl**: Single/multi-line text with validation
- **NumericInputControl**: Numbers with type constraints
- **SelectControl**: Single/multi-select with custom styling
- **DateTimeControl**: Date, time, or datetime selection
- **LocationControl**: GPS coordinate capture with accuracy requirements
- **MediaControl**: Photo, video, audio, file attachments
- **BooleanControl**: Yes/no, true/false input
- **GroupControl**: Logical grouping of related fields

#### Mobile Optimizations

Forms adapt to device capabilities and conditions:

- **Network Awareness**: Compress media on cellular connections
- **Battery Optimization**: Reduce GPS accuracy and animations on low battery
- **Device Integration**: Use native controls and input methods
- **Offline Support**: Cache forms and queue submissions

## Error Handling

### gRPC Status Codes

Standard gRPC status codes are used for request-phase failures — errors detected before execution begins. The server returns a non-OK gRPC status with no response body:

- `NOT_FOUND`: Resource does not exist
- `INVALID_ARGUMENT`: Invalid request parameters
- `PERMISSION_DENIED`: Access denied
- `RESOURCE_EXHAUSTED`: Rate limiting or quota exceeded
- `FAILED_PRECONDITION`: Required state not met (e.g., job not in expected state)
- `INTERNAL`: Server error

`DEADLINE_EXCEEDED` and `CANCELLED` may arrive as gRPC-level status codes from client deadlines or transport-layer cancellation. Server-detected execution timeouts and server-initiated cancellations are reported via `ErrorDetail` (see [Execution Errors](#execution-errors)).

### Application Errors

Application-specific errors are returned in response messages using the canonical
`ErrorDetail` (the former `EditError` and `SpecDiagnostic` string-code types were
retired in favor of the one shared error model). For example, `EditResult.error`
and `ApplyEditsResponse.error` carry an `ErrorDetail`:

```protobuf
message ErrorDetail {
  int32 code = 1;                    // Numeric application error code
  string message = 2;               // Human-readable error message
  map<string, string> details = 3;  // Additional machine-readable context
  // ... optional execution-context fields 4-8
}
```

### Validation Errors

Form validation, spec diagnostics, and quality issues share one ascending
`Severity` enum (`common.proto`); numeric casts preserve INFO < WARNING < ERROR:

```protobuf
enum Severity {
  SEVERITY_UNSPECIFIED = 0;
  SEVERITY_INFO = 1;     // Informational only
  SEVERITY_WARNING = 2;  // Shows warning but allows submission
  SEVERITY_ERROR = 3;    // Prevents submission
}
```

### Execution Errors

Process, pipeline, render, build, and deployment execution errors use a structured `ErrorDetail` model with machine-parseable codes, domain categories, and retryability classification. Execution-phase failures — errors that occur after the server begins executing a plan, pipeline, render, build, or deployment — are always reported through `ErrorDetail` rather than gRPC status codes, so the structured error model is available to the client. The error surface is consistent across execution modes:

- **Streaming** (`ExecutePlanStream` / `ExecutePipelineStream` / `ExecuteRenderStream` / `ExecuteBuildStream` / `ExecuteDeploymentStream`): A terminal `error` event carries the `ErrorDetail`.
- **Unary** (`ExecutePlan` / `ExecutePipeline` / `ExecuteRender` / `ExecuteBuild` / `ExecuteDeployment` / `RollbackDeployment`): The gRPC status is `OK` and the response `outcome` oneof carries either `result` or `error`. The `oneof` guarantees mutual exclusion (at most one branch is set on the wire); servers MUST populate exactly one.
- **Async results** (`GetJobResult` / `GetPipelineJobResult` / `GetRenderJobResult` / `GetBuildJobResult` / `GetDeploymentJobResult`): The gRPC status is `OK` and the response `outcome` oneof carries `result` or `error` for completed/failed jobs.

| Category | Description |
|----------|-------------|
| `validation` | Plan or pipeline definition is structurally invalid |
| `authorization` | Caller lacks required permissions |
| `policy` | Operation violates platform policy |
| `execution` | Runtime failure during step execution |
| `artifact` | Artifact production or storage failure |
| `packaging` | Build or packaging failure |
| `deployment` | Deployment or publication failure |

Each error includes a `retryability` field to guide client recovery:

| Retryability | Client Action |
|-------------|---------------|
| `fix_plan_and_retry` | Revise the plan and resubmit |
| `fix_data_and_retry` | Address source data issues |
| `insufficient_quota` | Request quota increase or reduce scope |
| `transient_backend_error` | Retry the same request |
| `permanent_failure` | Operation cannot succeed as specified |

## Security Considerations

### Authentication

The protocol does not prescribe authentication mechanisms. Implementations may use:

- **API Keys**: Simple token-based authentication
- **OAuth 2.0**: Industry standard for web/mobile apps
- **JWT**: Self-contained tokens with claims
- **mTLS**: Mutual TLS for service-to-service

### Authorization

Access control is service-specific. Consider:

- **Service-level**: Can user access this feature service?
- **Layer-level**: Can user read/write this layer?
- **Feature-level**: Can user edit this specific feature?
- **Field-level**: Can user see/modify this attribute?

### Data Privacy

Sensitive data handling:

- **Location Privacy**: GPS coordinates may be sensitive
- **Media Privacy**: Photos may contain PII
- **Audit Logs**: Track data access for compliance
- **Encryption**: Protect data in transit and at rest

## Performance Considerations

### Streaming

Use streaming for:

- **Large Result Sets**: > 1000 features
- **Real-time Updates**: Live collaboration
- **Progressive Loading**: Improve perceived performance

### Caching

Consider caching strategies for:

- **Form Definitions**: Cache on device for offline use
- **Layer Metadata**: Reduce repeated metadata requests
- **Spatial Reference**: Cache CRS definitions
- **Media Thumbnails**: Cache preview images

### Pagination

For non-streaming queries, use offset-based pagination:

```protobuf
message QueryFeaturesRequest {
  reserved 8, 9; // Retired int32 result_offset / result_record_count
  int64 result_offset_long = 20;
  int64 result_record_count_long = 21;
}
```

## Versioning

The protocol is versioned by its proto package (`geospatial.v1`).
Within a major version, all releases maintain **wire and JSON compatibility**:
existing serialized messages remain deserializable, and JSON field names do not change.

| Change Type | Examples | Compatibility |
|-------------|----------|:-------------:|
| Additive | New optional field, new enum value, new RPC | Safe within major version |
| Documentation | Comment or spec updates | Safe within major version |
| Breaking | Remove/rename field, change type/number | Requires new major version |

For the full versioning policy, deprecation rules, and breaking-change governance process,
see [`VERSIONING.md`](../VERSIONING.md).

## Implementation Guidelines

### Server Implementation

- **Spatial Indexing**: Use spatial indexes for query performance
- **Transaction Support**: Implement rollback for failed edits
- **Connection Pooling**: Manage database connections efficiently
- **Rate Limiting**: Protect against abuse
- **Dry-Run Isolation**: `DryRunPlan`, `DryRunPipeline`, `DryRunRender`, `DryRunBuild`, and `DryRunDeployment` must not modify persistent state or produce side effects
- **Job Cancellation**: `CancelJob` / `CancelPipelineJob` / `CancelRenderJob` / `CancelBuildJob` / `CancelDeploymentJob` is best-effort; the server should transition the job to `CANCELLED` as soon as practical but may complete the current stage first
- **Health Stream Lifetime**: `StreamDeploymentHealth` servers may terminate a long-lived health stream with `DEADLINE_EXCEEDED` after a documented idle window; clients are expected to reconnect
- **Node ID Population**: Populate `node_id` in `StageResult`, `PlanValidationIssue`, and `ErrorDetail` — and `current_node_id` in `JobProgress` — with the step or stage identifier from the originating service

### Client Implementation

- **Connection Management**: Reuse gRPC channels
- **Error Handling**: Implement retry logic with backoff; use the `retryability` field in `ErrorDetail` to decide whether to retry, revise, or abort
- **Offline Support**: Cache data and queue operations
- **Progress Reporting**: Show progress for long operations
- **Streaming Consumption**: Consume `ExecutePlanStream` / `ExecutePipelineStream` / `ExecuteRenderStream` / `ExecuteBuildStream` / `ExecuteDeploymentStream` events incrementally; expect interleaved `progress`, `stage_result`, and a terminal `result` or `error` event. For `StreamDeploymentHealth`, expect continuous `DeploymentHealthEvent` messages and be prepared to reconnect after `DEADLINE_EXCEEDED`.

## Compliance and Standards

### OGC Compatibility

While gRPC-native, the protocol aligns with OGC standards:

- **Simple Features**: Geometry model based on OGC SF
- **Filter Encoding**: Where clauses follow SQL patterns
- **CRS**: Coordinate reference systems per OGC standards

### OpenRosa Compatibility

Form definitions provide equivalent functionality to OpenRosa:

- **XForm Elements**: All XForm capabilities represented
- **Validation Rules**: Constraint and relevance expressions
- **Media Handling**: Photo, video, audio attachments

## Future Considerations

### Planned Enhancements

- **Vector Tiles**: Streaming tile-based data access
- **Temporal Support**: Time-aware queries and features
- **Raster Data**: Support for imagery and grids
- **3D Geometries**: Enhanced 3D spatial operations

### Standards Submission

This protocol may be submitted to relevant standards bodies:

- **OGC**: Open Geospatial Consortium for geospatial standards
- **IETF**: Internet Engineering Task Force for protocol standards
- **ISO**: International Organization for Standardization

## Native feature metadata

`FeatureService.DescribeService` and `DescribeLayer` are unary RPCs, including
on gRPC-Web. They describe the canonical service/catalog schema without reading
feature rows or depending on a GeoServices REST metadata document. Rendering,
symbols, labels and legend presentation remain in the MapLibre style.

`DescribeService` returns one `ServiceDescriptor` and a bounded page of
`LayerSummary` entries, including non-spatial tables (`GEOMETRY_TYPE_NONE`).
A zero page size selects a bounded server default; a negative size is
`INVALID_ARGUMENT`. Servers cap larger requested sizes to their configured
maximum. A next-page token is opaque, bound to the service, caller and discovery
parameters, and must be reauthorized on use. Invalid or expired tokens produce
`INVALID_ARGUMENT`. Only accessible layers and relationships may be returned;
metadata calls use the same service/layer authorization and API-enablement
checks as queries. Disabled endpoints fail rather than falling back to REST.
Unimplemented metadata RPCs return `UNIMPLEMENTED`.

`DescribeLayer` returns a `LayerDescriptor` for a spatial layer or table. Domain
codes, range endpoints, subtype codes and attribute defaults use `AttributeValue`
and the declared field type. An absent default inherits or supplies no default;
`null_value` is an explicit null. A subtype's absent domain override inherits
the field domain; selected `clear_domain = true` removes it. Selecting false is
invalid. Templates contain attribute defaults only. Related layer identifiers
are scoped to the described service, and relationship keys always name the
origin and destination fields regardless of the described layer's role.

Capabilities report implemented operations authorized for this caller. A false
or absent capability never grants permission. Service flags are upper bounds;
layer and feature authorization still apply to every operation. Missing optional
editing flags mean unknown; clients must not assume permission from them.
Editor-tracking fields remain server-owned even when a template supplies them.
Time extents and edit timestamps use UTC epoch milliseconds, preserving epoch
zero through optional presence. The time zone is an IANA name; an empty zone
means unknown. Temporal field values retain their declared attribute semantics.
Attachment limits use bytes; zero means unspecified/unavailable, never unlimited.
Metadata does not itself enable attachment, related-record or temporal RPCs.

### Related-record queries

`FeatureService.QueryRelatedRecords` resolves `relationship_id` from the authorized
origin layer's `RelationshipDescriptor`, including its declared role and join
direction; clients never supply join field names or a destination layer override. Both origin and destination resources, row scopes,
field visibility, filters and geometry permissions apply. Inaccessible resources
and relationships follow the same non-disclosure rules as feature queries. A
relationship whose backing storage cannot execute the declared join fails with
`FAILED_PRECONDITION`, rather than falling back to a different protocol.

`object_ids` must be nonempty, distinct, and within the advertised server query
limits. Invalid selectors, negative page sizes, malformed filters, inaccessible
requested fields and invalid continuation tokens fail the whole call before any
rows are returned. Missing or inaccessible origin rows produce no group. An
accessible origin with no visible matches produces an empty group, once across
the complete traversal. Hidden join keys must never be added to output fields to
implement attribution.

Results are grouped by origin object ID. A destination matching multiple origins
appears in each corresponding group. The server applies `page_size` to the total
number of destination rows across groups, not independently to each origin, and
also bounds the number of groups and the total serialized response size. Zero
selects a finite server default; a positive size above the server limit is
rejected. A group may continue on a later page; callers append groups sharing an
origin identity. Each destination row appears once per origin during a stable
data traversal, ordered by origin ID then destination object ID. Every nonterminal
page must advance even when origins have no visible matches. Only an empty
`next_page_token` signals exhaustion.

Tokens bind the authenticated scope, service, origin layer, relationship,
selectors, projection, filter, spatial reference and page size; token reuse with
changed parameters is `INVALID_ARGUMENT`. Tokens are opaque, expire, and must not
reveal hidden keys. Servers may reject an expired or invalidated traversal with
`FAILED_PRECONDITION`; clients restart rather than silently skipping data. No
snapshot isolation across separate calls is implied. Concurrent mutations may
change traversal membership, just as for ordinary paged feature queries.

### Service-wide edit batches

`FeatureService.ApplyServiceEdits` accepts bounded `ServiceLayerEdits` entries for
one service. Layer IDs must be distinct and results preserve input layer order;
per-operation results preserve add, update and delete order within each layer.
The single-layer edit identity, typed-value and error rules apply to each entry.
The server preflights authorization, resource existence, capability, schema,
selectors and total mutation/payload limits across **all** layers before any
write. Invalid batch shape or values yield `INVALID_ARGUMENT`; unsupported
transaction/storage capabilities yield `FAILED_PRECONDITION`; resource visibility
uses the single-layer non-disclosure policy. These whole-call failures commit
nothing and return no response message.

With `rollback_on_failure = true`, the server must use one atomic transaction
across all addressed layers. It must reject unsupported cross-layer transactions
before writing and must never downgrade to independent per-layer transactions.
Layers execute in request order, enabling a parent add followed by child edits
that refer to a client-generated global ID. A runtime row failure rolls back all
layers. The successful RPC response includes a global `error` and per-row
outcomes; any previously successful row outcome describes an attempted operation
and does not imply a commit. Unattempted operations receive explicit failed
outcomes, so every submitted mutation has a result. Missing update/delete targets
retain the single-layer whole-call `NOT_FOUND` behavior with no committed writes.

With `rollback_on_failure = false`, row-level failures return an OK RPC with
per-row errors and other eligible mutations may commit. Authorization, malformed
values and unsupported capability errors remain whole-call preflight failures.
A transport or unexpected server failure after writes leaves the outcome unknown;
clients must not infer rollback from a non-OK RPC.

The optional `idempotency_key` covers the complete ordered request and is scoped
to the authenticated caller and service. Repeating the same request within the
server's deduplication window returns its original complete outcome, including
partial or rolled-back outcomes, without repeating any mutation. Reusing a key
with a changed request yields `INVALID_ARGUMENT` without additional writes.
Concurrent equivalent submissions must be deduplicated atomically. An absent key
provides no retry guarantee; clients must not automatically retry writes with
unknown outcomes. Browser clients invoke these unary RPCs through gRPC-Web.

## Feature attachments

The additive attachment RPCs use unary requests and responses throughout, so
browser clients can use gRPC-Web for both small files and resumable large uploads.
Download grants return short-lived signed URLs. See [native attachments](features/attachments.md)
for authorization, limits, retries, session recovery and publication semantics.

## 3D scene catalog and resolution

`SceneService` provides typed discovery (`ListScenes`), descriptive metadata
(`GetScene`), and canonical runtime endpoint resolution (`ResolveScene`).

### Independent catalog axes

`SceneMetadata` and `ResolveSceneResponse` model two independent axes:

- **`serving_format` (`SceneServingFormat`)**: the canonical persisted serving
  representation registered for the scene (`3d-tiles`, `quantized-mesh`, or
  `copc`). Compatibility projections such as I3S are never registered as
  canonical stores on this axis.
- **`content_kind` (`SceneContentKind`)**: the semantic content kind
  (`3d-object`, `building`, `point-cloud`, `terrain`, `unclassified`, or
  `vector-3d`). Legacy records without trustworthy semantic provenance must
  emit `SCENE_CONTENT_KIND_UNCLASSIFIED` (a non-zero wire value so it
  serializes explicitly) and must never default to
  `SCENE_CONTENT_KIND_THREE_D_OBJECT`.

Clients and protocol adapters must not infer one axis from the other.

### Runtime resolution and closed endpoint formats

`ResolveScene` is the sole authority for runtime endpoint and delivery
transport selection. Each `ResolvedSceneEndpoint` identifies its stable
`endpoint_id`, closed `endpoint_format` (`SceneEndpointFormat`: `3d-tiles`,
`i3s`, `quantized-mesh`, or `copc`), `media_type`, `auth` requirement, stable
`links` (including navigating back to scene metadata), and a discriminated
`delivery` transport (`oneof delivery`).

`endpoint_format` describes the resolved serving projection at that endpoint;
advertising an `i3s` endpoint does not imply I3S is the canonical stored
representation.

### Discriminated delivery transports

- **HTTP delivery (`SceneHttpDelivery`)**: carries a credential-free absolute
  endpoint `url`. When the HTTP delivery is protected, `access_session`
  (`SceneAccessSessionAffordance`) carries the credential-free `href` and
  explicit `method` (for example `POST`). Clients must invoke the returned
  `POST` affordance against `access_session.href` and must never assume `GET`
  or synthesize a Honua REST route. Unprotected HTTP deliveries omit
  `access_session`.
- **gRPC `TileService` delivery (`SceneGrpcTileDelivery`)**: carries an
  absolute, credential-free public `target_uri`, explicit `authority`, closed
  `transport_profile` (`SCENE_GRPC_TRANSPORT_PROFILE_GRPC` or
  `SCENE_GRPC_TRANSPORT_PROFILE_GRPC_WEB`), `tls_required`, `service_name`
  (`geospatial.v1.TileService`), resolved `scene_id` binding, and typed
  operations `get_tile` (`geospatial.v1.TileService/GetTile`, unary) and
  `stream_tiles` (`geospatial.v1.TileService/StreamTiles`, server-streaming).
  Clients select the native-gRPC or gRPC-Web host, port, and channel directly
  from resolution without out-of-band target or service knowledge. gRPC
  delivery has no `access_session` member.

### Single canonical policy and credential boundaries

The same canonical availability, entitlement, authorization, and evidence
decision governs every advertised transport. Servers must enforce that policy
on `TileService.GetTile` and `TileService.StreamTiles` as well as on
`SceneService.ResolveScene`; clients must never treat direct `TileService`
knowledge as a selection or authorization bypass.

Protobuf messages, fixtures, logs, and durable scene plans must never carry
user-info targets, bearer tokens, API keys, cookies, signed URLs,
access-session results, or expiring grants. For gRPC delivery, authentication
remains per-call gRPC metadata attached by the host only at invocation time.
