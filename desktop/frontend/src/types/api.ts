export type ExecutionMode = 'local' | 'cloud_api';
export type TaskKind = 'figurine' | 'dimension';
export type DeliveryMode = 'print' | 'digital';
export type MaterialMode = 'geometry' | 'original' | 'reference';
export type JobFilter = 'all' | 'active' | 'attention' | 'done' | 'printable';

export interface StructuredError {
  error: string;
  message: string;
  code: string;
  retriable?: boolean;
  details?: Record<string, unknown>;
}

export interface WorkflowStage {
  id: string;
  label: string;
  detail?: string;
}

export interface LocalModelSummary {
  id: string;
  label: string;
  max_views?: number;
  precision_supported?: boolean;
  installed?: boolean;
  note?: string;
}

export interface CloudProviderMeta {
  label: string;
  endpoint?: string;
  configured?: boolean;
}

export interface CloudModelOption {
  id: string;
  provider: string;
  label: string;
  max_views?: number;
  url_mode?: 'sides' | 'optional' | 'required';
  cost?: string;
  source_material?: boolean;
  configured?: boolean;
  local_planning?: boolean;
}

export interface AppConfig {
  local?: {
    planning?: string;
    geometry?: string;
    default_model?: string;
    models?: LocalModelSummary[];
  };
  blender?: boolean;
  freecad?: boolean;
  cloud_settings_revision?: string | null;
  cloud_api?: {
    planning?: string;
    geometry?: string;
    provider?: string;
    configured?: boolean;
    providers?: Record<string, boolean>;
  };
  cloud_catalog?: {
    providers: Record<string, CloudProviderMeta>;
    models: CloudModelOption[];
    default_provider?: string;
    default_model?: string;
  };
  workflows?: Record<string, WorkflowStage[]>;
  [key: string]: unknown;
}

export interface DiagnosticCheck {
  diagnostic_id?: string;
  id: string;
  label: string;
  status: 'ok' | 'ready' | 'missing_config' | 'unreachable' | 'starting' | 'start_failed' | 'error' | string;
  message: string;
  repair_action?: string | null;
  repair_label?: string;
  guide?: string;
  candidates?: string[];
  model_download?: string;
  downloaded?: number;
  total?: number;
}

export interface DiagnosticsResponse {
  checks: DiagnosticCheck[];
  repair_errors?: Record<string, string>;
  environment?: {
    workspace: string;
    tools: string;
    ollama: string;
    comfy: string;
    blender?: string | null;
    warning?: string;
  };
}

export interface ActivityLogEntry {
  key: string;
  time: string;
  event: string;
  kind?: string;
  area?: string;
  section?: string;
  action?: string;
  operation?: string;
  status?: string;
  tool?: string;
  phase?: string;
  error_code?: string | null;
  error_type?: string;
  elapsed_ms?: number;
  component?: string;
  case_id?: string;
  job_id?: string;
  check?: string;
  previous_phase?: string;
  stage?: string;
  repeat_count?: number;
  retry_count?: number;
  http_status?: number;
  exit_code?: number;
  missing_files?: string[];
}

export interface JobRequestSpec {
  mode: ExecutionMode;
  kind: TaskKind;
  title: string;
  description?: string;
  pipeline?: string;
  height_mm?: number;
  length_mm?: number | null;
  width_mm?: number | null;
  hole_mm?: number | null;
  tolerance_mm?: number;
  quality_preset?: string;
  delivery?: DeliveryMode;
  material_mode?: MaterialMode;
  bind_rig?: boolean;
  local_model?: string;
  cloud_model?: string;
  cloud_views?: string[];
  source_views?: Record<string, string>;
  print?: {
    material?: string;
    nozzle_mm?: number;
    layer_height_mm?: number;
  };
  [key: string]: unknown;
}

export interface JobAction {
  id: 'retry' | 'clone_local' | 'clone_tokenhub' | 'clone_compare' | 'clone_other';
  confirmation?: 'paid' | 'import' | null;
  model?: string;
  cloud?: { provider: string | null; planner: 'ollama' | 'dashscope'; revision?: string | null; label?: string; cost?: string | null };
}

export interface DefectPoint {
  x?: number;
  y?: number;
  z?: number;
  position?: [number, number, number];
  position_m?: [number, number, number];
  value_mm?: number | null;
  kind?: string;
  label?: string;
  detail?: string;
  severity?: string;
  part?: string;
}

export interface QualityReport {
  candidates?: Record<string, {
    score?: number;
    mean_iou?: number;
    silhouette_iou?: number;
    components?: number;
    error?: string;
  }>;
  selected?: string | null;
  border_views?: string[];
  refinement?: { applied?: boolean; reason?: string } | null;
  repair?: {
    dimensions_mm?: number[];
    target_mm?: number[];
    deviation_mm?: number;
    tolerance_mm?: number;
    nonmanifold_edges?: number;
    passed?: boolean;
    bore?: Record<string, unknown>;
    repair_rounds?: number;
  } | null;
  readback?: Record<string, {
    passed?: boolean;
    dimensions_mm?: number[];
    deviation_mm?: number;
    bore?: Record<string, unknown>;
  }>;
}

export interface JobSummary {
  id: string;
  status: string;
  display_status?: string;
  stage: string;
  created_at: string;
  updated_at?: string;
  title?: string;
  mode?: ExecutionMode;
  kind?: TaskKind;
  compatible?: boolean;
  compatibility_error?: string;
  execution_warning?: string;
  request?: Partial<JobRequestSpec>;
  models?: Record<string, string>;
  artifacts?: string[];
  bundle_available?: boolean;
  repair_source?: string | null;
  migration?: { held?: boolean; warnings?: string[] };
  details?: Record<string, unknown>;
}

export interface JobDetail extends JobSummary {
  request: JobRequestSpec;
  models: Record<string, string>;
  details: Record<string, unknown>;
  artifacts: string[];
  error?: string | null;
  workflow?: WorkflowStage[];
  actions?: JobAction[];
  quality_report?: QualityReport | null;
  precision_report?: QualityReport | null;
  paired?: JobDetail | null;
}

export interface JobListResponse {
  items: JobSummary[];
  next_cursor?: string | null;
  active_count?: number;
  worker_online?: boolean;
}

export interface ProgressEvent {
  id?: number;
  at?: string;
  time?: string;
  stage?: string;
  level?: 'info' | 'warning' | 'error' | 'ok' | string;
  title?: string;
  message?: string;
}

export interface LivePreviewFrame {
  stage: string;
  revision?: string | null;
  model_revision?: string | null;
}

export interface JobLiveState {
  status: string;
  stage: string;
  updated_at?: string;
  percentage: number;
  workflow?: WorkflowStage[];
  completed?: string[];
  elapsed_seconds?: number;
  events: ProgressEvent[];
  previews: LivePreviewFrame[];
  recovery_count?: number;
  cloud?: {
    phase?: string;
    label?: string;
    progress?: number | null;
    next_poll_at?: string | null;
    provider?: string;
    model?: string;
    job_id?: string;
    request_id?: string;
    credits?: unknown;
  } | null;
}

// ---------- Repair Workbench ----------

export type RepairMode = 'manual' | 'auto';
export type RepairUnit = 'mm' | 'cm' | 'm' | 'inch';
export type RepairStep =
  | 'cleanup'
  | 'normals'
  | 'holes'
  | 'intersections'
  | 'fragments'
  | 'remesh'
  | 'union';

export interface RepairOptions {
  mode: RepairMode;
  unit: RepairUnit;
  material: 'PLA' | 'PETG' | 'TPU' | '其他';
  nozzle_mm: number;
  layer_mm: number;
  orientation: 'Z+' | 'Z-' | 'Y+' | 'Y-' | 'X+' | 'X-';
  priority: 'any' | 'keep_z';
  steps: RepairStep[];
  wall_mm: number;
  overhang_deg: number;
  hole_mm: number;
  fragment_mm: number;
  voxel_mm: number;
  height_mm: number;
  tolerance_mm: number;
  bore_mm: number;
  p95_mm: number;
  max_drift_mm: number;
  target_mm: [number | null, number | null, number | null];
}

export interface RepairOperationState {
  id?: string;
  kind?: string;
  action?: 'analyze' | 'apply';
  state: 'running' | 'completed' | 'failed' | string;
  stage?: string;
  percentage?: number;
  message?: string;
  started_at?: string;
  updated_at?: string;
  events?: ProgressEvent[];
}

export interface RepairProjectSummary {
  id: string;
  name: string;
  format: string;
  updated?: string;
  created?: string;
  source_job?: string | null;
  source_name?: string;
  latest?: string | null;
  candidate?: string | null;
  result?: string | null;
  operation?: RepairOperationState | null;
}

export interface RepairReportCheck {
  id?: string;
  label?: string;
  name?: string;
  status: 'pass' | 'passed' | 'warn' | 'warning' | 'attention' | 'fail' | 'failed' | 'unmeasured' | string;
  summary?: string;
  message?: string;
  detail?: string;
  measured?: unknown;
  threshold?: unknown;
  unit?: string;
}

export interface RepairReport {
  summary?: Record<string, unknown>;
  checks?: RepairReportCheck[] | Record<string, unknown>;
  metrics?: Record<string, unknown>;
  topology?: Record<string, unknown>;
  dimensions_mm?: number[];
  parts?: Array<Record<string, unknown>>;
  markers?: DefectPoint[];
  issues?: DefectPoint[];
  actions?: Array<string | Record<string, unknown>>;
  orientations?: Array<Record<string, unknown>>;
  adoption?: {
    automatic: boolean;
    blocking: string[];
    review: string[];
  };
  before?: RepairMetrics;
  after?: RepairMetrics | null;
  placement?: { direction: string; metrics?: RepairMetrics };
  surface?: { passed?: boolean; p95_limit_mm?: number; max_sample_limit_mm?: number };
  readback?: { matched?: boolean; closed?: boolean; components?: number };
  '3mf'?: { parts?: number };
  '3mf_issue'?: string;
  exports?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface RepairMetrics {
  dimensions_mm?: number[];
  fits_a1?: boolean;
  triangles?: number;
  components?: number;
  boundary_edges?: number;
  nonmanifold_edges?: number;
  nonmanifold_vertices?: number;
  degenerate_faces?: number;
  inconsistent_normals?: number;
  duplicates?: number;
  openings?: number;
  intersection_check?: { status: string; found_pairs: number; between_parts?: number };
  wall?: { samples: number; thin_samples?: number; min_mm?: number | null; reason?: string };
  orientation?: { current?: RepairOrientation; suggested?: RepairOrientation; choices?: RepairOrientation[] };
  measurements?: { dimensions_passed: boolean; target_mm?: Array<number | null>; tolerance_mm?: number; deviation_mm?: Array<number | null> } | null;
  bore?: { passed: boolean; sampled_diameters_mm?: number[]; target_mm?: number; open?: boolean } | null;
  markers?: DefectPoint[];
}

interface RepairOrientation {
  axis: string;
  sign: number;
  fits_a1: boolean;
  overhang_pct: number;
  contact_mm2: number;
  dimensions_mm: number[];
}

export interface RepairVersionInfo {
  id: string;
  report: RepairReport;
  files?: string[];
}

export interface RepairTrialRecord {
  version: string;
  stage: 'slicer' | 'a1';
  result: 'pass' | 'fail';
  note?: string;
  recorded_at?: string;
}

export interface RepairProjectDetail extends RepairProjectSummary {
  source_bytes?: number;
  source_sha256?: string;
  sources?: Array<{ file: string; bytes: number; sha256: string; name?: string }>;
  options?: Partial<RepairOptions>;
  design?: {
    kind?: string;
    parameters?: Record<string, number | null>;
    finished_mesh?: boolean;
  } | null;
  previous?: string[] | null;
  preview: Partial<Record<'original' | 'candidate' | 'adopted', string>>;
  versions: Partial<Record<'original' | 'candidate' | 'adopted', RepairVersionInfo>>;
  report?: RepairReport | null;
  trials?: RepairTrialRecord[];
}

// ---------- Cloud Settings & Local Models ----------

export interface CloudSettingsPublic {
  providers: Record<string, Record<string, unknown>>;
  storage: 'windows' | 'session';
  load_error?: boolean;
}

export interface CloudHistoryEntry {
  id: string;
  provider: string;
  saved_at: string | null;
}

export interface CloudHistoryDetail extends CloudHistoryEntry {
  values: Record<string, unknown>;
}

export interface LocalModelRecord {
  diagnostic_id?: string | null;
  id: string;
  label: string;
  description?: string;
  runtime?: string;
  max_views?: number;
  precision_supported?: boolean;
  state: 'ready' | 'downloading' | 'pausing' | 'paused' | 'verifying' | 'missing' | 'error' | string;
  current_bytes?: number;
  total_bytes?: number;
  release_bytes?: number;
  managed?: boolean;
  installed?: boolean;
  installation?: string;
  used?: boolean;
  remove_files?: string[];
  available_sources?: string[];
  download_source?: string | null;
  readiness?: {
    phase?: 'probe' | 'smoke' | null;
    weights?: string;
    environment?: string;
    smoke?: string;
    message?: string;
  };
  remove_token?: string;
  message?: string;
  error?: string;
  source?: string;
}

export interface LocalModelsStatus {
  models: LocalModelRecord[];
  sources: Record<string, string>;
}

export interface PlanningModelStatus {
  model: string;
  service: string;
  service_message: string;
  source?: 'official_fallback';
  installed: boolean;
  phase?: 'starting' | 'downloading' | 'verifying' | 'completed' | 'failed';
  downloaded?: number;
  total?: number;
  error?: string;
  diagnostic_id?: string;
}

// ---------- Storage, Export & Migration ----------

export interface ExportLocationInfo {
  path: string;
  custom: boolean;
  fallback?: boolean;
}

export interface MigrationScanResult {
  source: string;
  token: string;
  total: number;
  new: number;
  duplicates: number;
  missing: number;
  held: number;
  conflicts: string[];
  bytes: number;
  free_bytes: number;
  settings?: boolean;
}

export interface MigrationBatchState {
  phase?: string;
  state?: string;
  source?: string;
  verified?: number;
  total?: number;
  report?: {
    imported?: string[];
    duplicates?: number;
    skipped_conflicts?: string[];
    held?: number;
    warnings?: Record<string, string[]>;
    settings?: string;
    settings_rollback?: string;
  };
  error?: string;
  rollback_available?: boolean;
  can_resume?: boolean;
  can_discard?: boolean;
}

export interface MigrationStatus {
  workspace: string;
  tools: string;
  free_bytes: number;
  busy: boolean;
  batch: MigrationBatchState | null;
}

// ---------- Legacy History Import ----------

export interface LegacyImportedJob {
  id: string;
  title?: string;
  status?: string;
  mode?: string;
  kind?: string;
  created_at?: string;
  model_path?: string | null;
  poster_path?: string | null;
  artifacts?: string[];
  bundle_available?: boolean;
}

export interface LegacyEngineStatus {
  protocol: number;
  workspace?: string;
  source?: string | null;
  source_jobs?: LegacyImportedJob[];
  imports: LegacyImportedJob[];
}

export interface LegacySourceSelection {
  source: string;
  jobs: LegacyImportedJob[];
}
