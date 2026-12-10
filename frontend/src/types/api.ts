export type KnowledgeSource = "shared" | "local" | "both";
export type CourseDiscoveryScope = "my_semester" | "my_academic_year" | "all_semesters";

export interface User {
  id: string;
  university_id: string;
  email: string;
  full_name: string;
  student_roll_no: string | null;
  program_id?: string | null;
  admission_batch_year?: number | null;
  current_academic_year_id?: string | null;
  current_year_of_study?: number | null;
  current_semester_number?: number | null;
  preferred_knowledge_source?: KnowledgeSource;
  is_active: boolean;
  is_verified: boolean;
  roles: string[];
  last_login_at: string | null;
  created_at: string;
}

export interface StudentProfile {
  user: User;
  university_name: string;
  university_slug: string;
  program_name: string | null;
  program_code: string | null;
  academic_year_label: string | null;
  computed_year_of_study: number | null;
  computed_semester_number: number | null;
  year_of_study_label: string | null;
  is_progression_overridden: boolean;
}

export interface AcademicOptions {
  university: {
    id: string;
    name: string;
    slug: string;
    email_domains: string[];
  };
  programs: Array<{
    id: string;
    code: string;
    name: string;
    degree_type: string | null;
    duration_years: number | null;
  }>;
  academic_years: Array<{
    id: string;
    label: string;
    is_current: boolean;
  }>;
  semesters: Array<{
    id: string;
    program_id: string;
    academic_year_id: string;
    number: number;
    label: string;
  }>;
}

export interface TokenPairResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface University {
  id: string;
  name: string;
  slug: string;
  email_domains: string[];
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AcademicProgram {
  id: string;
  university_id: string;
  name: string;
  code: string;
  degree_type: string | null;
  duration_years: number | null;
  created_at: string;
}

export interface AcademicYear {
  id: string;
  university_id: string;
  label: string;
  start_date: string | null;
  end_date: string | null;
  is_current: boolean;
  created_at: string;
}

export interface Semester {
  id: string;
  program_id: string;
  academic_year_id: string;
  number: number;
  label: string;
  created_at: string;
}

export interface Subtopic {
  id: string;
  topic_id: string;
  title: string;
  description: string | null;
  sequence_order: number;
  created_at: string;
}

export interface TopicPrerequisite {
  prerequisite_topic_id: string;
  title: string;
  unit_id: string | null;
  strength: "required" | "recommended";
}

export interface Topic {
  id: string;
  course_id: string;
  unit_id: string | null;
  title: string;
  slug: string;
  description: string | null;
  summary_text: string | null;
  difficulty_level: string | null;
  estimated_minutes: number | null;
  sequence_order: number;
  subtopics: Subtopic[];
  prerequisites: TopicPrerequisite[];
  created_at: string;
  updated_at: string;
}

export interface CourseUnit {
  id: string;
  course_id: string;
  unit_number: number | null;
  title: string;
  description: string | null;
  sequence_order: number;
  topics: Topic[];
  created_at: string;
  updated_at: string;
}

export interface Course {
  id: string;
  university_id: string;
  program_id: string | null;
  semester_id: string | null;
  program_name: string | null;
  semester_label: string | null;
  semester_number?: number | null;
  academic_year_id?: string | null;
  academic_year_label?: string | null;
  code: string;
  title: string;
  slug: string;
  description: string | null;
  academic_session?: string | null;
  section?: string | null;
  approval_status?: string;
  is_local_personal?: boolean;
  access_policy: "university_open" | "enrollment_required" | "invite_only";
  is_published: boolean;
  active_version_id: string | null;
  unit_count: number;
  topic_count: number;
  document_count: number;
  is_enrolled: boolean;
  created_at: string;
  updated_at: string;
}

export interface CourseDetail extends Course {
  university_name?: string | null;
  embedding_model_name?: string | null;
  embedding_dimension?: number | null;
  mcp_available?: boolean;
  units: CourseUnit[];
}

export interface DashboardSummary {
  total_courses: number;
  published_courses: number;
  total_units: number;
  total_topics: number;
  total_indexed_documents: number;
  total_processed_chunks: number;
  active_students: number;
  failed_jobs_count: number;
  recent_uploads: Array<{
    document_id: string;
    title: string;
    course_title: string;
    content_type: string;
    verification_status: string;
    created_at: string;
  }>;
  failed_jobs: Array<{
    job_id: string;
    document_id: string;
    document_title: string;
    error_stage: string | null;
    error_message: string | null;
    created_at: string;
  }>;
  course_statuses: Array<{
    course_id: string;
    code: string;
    title: string;
    is_published: boolean;
    unit_count: number;
    topic_count: number;
    document_count: number;
    chunk_count: number;
  }>;
}

export interface StudentSummary {
  id: string;
  email: string;
  full_name: string;
  student_roll_no: string | null;
  roles: string[];
  is_active: boolean;
  enrolled_courses_count: number;
  last_login_at: string | null;
  created_at: string;
}

export interface SystemSettings {
  app_name: string;
  app_env: string;
  storage_backend: string;
  max_upload_mb: number;
  embedding_provider: string;
  embedding_model_name: string;
  embedding_model_version: string;
  embedding_dimension: number;
  embedding_normalize?: boolean;
  pipeline_version?: string;
  reranker_enabled: boolean;
  reranker_model_name: string;
  active_db_embedding_models: Array<{
    id: string;
    provider: string;
    model_name: string;
    version: string;
    dimension: number;
    normalize_embeddings?: boolean;
    pipeline_version?: string;
    is_active: boolean;
  }>;
}

export type DocumentContentType =
  | "syllabus"
  | "professor_ppt"
  | "lecture_notes"
  | "pyq"
  | "solved_examples"
  | "reference_book"
  | "assignment"
  | "supplementary"
  | "other";

export interface ProcessingJob {
  id: string;
  document_id: string;
  document_version_id: string;
  document_title: string | null;
  course_id: string | null;
  status: string;
  attempt_count: number;
  max_attempts: number;
  error_stage: string | null;
  error_message: string | null;
  metrics_json: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentAsset {
  id: string;
  document_id: string;
  asset_type: string;
  page_number: number | null;
  slide_number: number | null;
  caption_text: string | null;
  ocr_text: string | null;
  width: number | null;
  height: number | null;
  created_at: string;
}

export interface DocumentItem {
  id: string;
  university_id: string;
  course_id: string;
  course_code?: string | null;
  course_title?: string | null;
  program_id?: string | null;
  program_name?: string | null;
  academic_year_id?: string | null;
  academic_year_label?: string | null;
  semester_id?: string | null;
  semester_label?: string | null;
  semester_number?: number | null;
  academic_session?: string | null;
  unit_id: string | null;
  topic_id: string | null;
  uploaded_by: string | null;
  title: string;
  original_filename: string;
  mime_type: string;
  file_extension: string;
  file_size_bytes: number;
  sha256_hash: string;
  content_type: string;
  instructor_name?: string | null;
  course_section?: string | null;
  attribution_author: string | null;
  attribution_source: string | null;
  license_type: string | null;
  visibility: string;
  verification_status: string;
  storage_backend: string;
  latest_job_status: string | null;
  chunk_count: number;
  asset_count: number;
  created_at: string;
  updated_at: string;
}

export interface DocumentDetail extends DocumentItem {
  latest_job: ProcessingJob | null;
  assets: DocumentAsset[];
}

export interface DocumentUploadResponse {
  duplicate: boolean;
  message: string;
  document: DocumentItem;
  job: ProcessingJob | null;
}

export interface DocumentChunk {
  id: string;
  document_id: string;
  course_id: string;
  unit_id: string | null;
  topic_id: string | null;
  subtopic_id: string | null;
  chunk_text: string;
  token_count: number;
  content_type: string;
  pedagogical_type: string;
  page_number: number | null;
  slide_number: number | null;
  lecture_number: number | null;
  sequence_number: number;
  source_metadata: Record<string, unknown>;
  created_at: string;
}

export type SourceOrigin = "shared_university_library" | "personal_local_knowledge";

export interface RetrievalCitation {
  chunk_id: string;
  document_id: string;
  document_title: string;
  content_type: string;
  attribution_author: string | null;
  contributor_name?: string | null;
  knowledge_source?: "shared" | "local";
  source_origin?: SourceOrigin;
  local_course_id?: string | null;
  course: { id: string; code: string; title: string };
  unit: { id: string; unit_number: number | null; title: string } | null;
  topic: { id: string; title: string } | null;
  page_number: number | null;
  slide_number: number | null;
  lecture_number: number | null;
  heading_path: string | null;
  asset_ids: string[];
}

export interface RetrievalResultItem {
  chunk_id: string;
  text: string;
  pedagogical_type: string;
  token_count: number;
  knowledge_source?: "shared" | "local";
  is_adjacent_expansion: boolean;
  citation: RetrievalCitation;
  scores: {
    vector_score: number | null;
    vector_rank: number | null;
    fts_score: number | null;
    fts_rank: number | null;
    rrf_score: number;
    rerank_score: number | null;
    final_score: number;
  };
}

export interface RetrievalQueryResponse {
  course_id: string;
  query: string;
  detected_intent: string;
  intent_confidence: number;
  mode: string;
  source?: KnowledgeSource;
  sources_searched?: Array<"shared" | "local">;
  reranked: boolean;
  truncated_by_budget: boolean;
  total_returned: number;
  topic_context: {
    topic_id: string;
    title: string;
    unit_title: string | null;
    summary_text: string | null;
    subtopics: string[];
    prerequisites: Array<{ id: string; title: string }>;
  } | null;
  results: RetrievalResultItem[];
  timing: {
    embed_ms: number;
    vector_ms: number;
    fts_ms: number;
    rerank_ms: number;
    total_ms: number;
    cache_hit: boolean;
  };
}

export interface MCPTokenItem {
  id: string;
  name: string;
  token_prefix: string;
  scopes: string[];
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface MCPTokenCreateResponse {
  token: MCPTokenItem;
  raw_token: string;
}

export interface CourseContributor {
  id: string;
  course_id: string;
  user_id: string;
  full_name: string;
  email: string;
  permission_level: "uploader" | "editor" | "maintainer";
  created_at: string;
}

export interface CourseVersion {
  id: string;
  course_id: string;
  version_number: number;
  label: string;
  status: string;
  changelog: string | null;
  published_by: string | null;
  published_at: string | null;
  created_at: string;
}

export interface VerificationQueueItem {
  document_id: string;
  course_id: string;
  course_code: string;
  course_title: string;
  title: string;
  original_filename: string;
  content_type: string;
  attribution_author: string | null;
  attribution_source: string | null;
  license_type: string | null;
  uploader_name: string | null;
  uploader_email: string | null;
  verification_status: string;
  latest_job_status: string | null;
  created_at: string;
}

export interface DocumentReport {
  id: string;
  document_id: string;
  document_title: string;
  course_id: string;
  course_code: string;
  reported_by: string | null;
  reporter_email: string | null;
  reason: string;
  details: string | null;
  status: string;
  resolution_note: string | null;
  created_at: string;
  resolved_at: string | null;
}

export type TopicProgressStatus = "not_started" | "in_progress" | "completed";
export type TopicDifficulty = "easy" | "medium" | "hard";

export interface TopicProgressItem {
  topic_id: string;
  unit_id: string | null;
  unit_number: number | null;
  unit_title: string | null;
  title: string;
  sequence_order: number;
  status: TopicProgressStatus;
  difficulty: TopicDifficulty | null;
  marked_for_revision: boolean;
  revision_count: number;
  last_interacted_at: string | null;
  completed_at: string | null;
}

export interface CourseLearningProgress {
  course_id: string;
  last_studied_topic_id: string | null;
  last_studied_topic_title: string | null;
  last_studied_at: string | null;
  stats: {
    total_topics: number;
    completed: number;
    in_progress: number;
    not_started: number;
    marked_for_revision: number;
  };
  topics: TopicProgressItem[];
}

export interface NextTopicRecommendation {
  course_id: string;
  recommended_topic: TopicProgressItem | null;
  reason: string | null;
  blocked_topics_count: number;
  revision_due_count: number;
}

export interface StudentNote {
  id: string;
  user_id: string;
  course_id: string;
  unit_id: string | null;
  topic_id: string | null;
  title: string;
  content_md: string;
  is_private: boolean;
  created_at: string;
  updated_at: string;
}

export interface PackageValidationIssue {
  code: string;
  severity: "error" | "warning";
  message: string;
  details?: Record<string, unknown> | null;
}

export interface PackageEmbeddingProvenance {
  provider: string;
  model_name: string;
  model_version: string;
  dimension: number;
  distance_metric: string;
  normalize_embeddings: boolean;
  pipeline_version: string;
  chunking_config: Record<string, unknown>;
}

export interface PackageValidationResult {
  valid: boolean;
  schema_version: string | null;
  package_id: string | null;
  package_mode: "processed" | "full" | null;
  course_code: string | null;
  course_title: string | null;
  university_slug: string | null;
  program_code: string | null;
  semester_number: number | null;
  documents_count: number;
  chunks_count: number;
  embedding_provenance: PackageEmbeddingProvenance | null;
  target_course_id: string | null;
  course_exists: boolean;
  will_create_course: boolean;
  auto_publish_eligible: boolean;
  issues: PackageValidationIssue[];
  warnings: PackageValidationIssue[];
}

export interface PackageImportResult {
  course_id: string;
  course_code: string;
  course_title: string;
  course_version_id: string;
  version_number: number;
  version_label: string;
  published: boolean;
  package_id: string;
  package_mode: "processed" | "full";
  documents_imported: number;
  chunks_imported: number;
  assets_imported: number;
  units_upserted: number;
  topics_upserted: number;
  embeddings_recomputed: number;
  embeddings_imported: number;
  warnings: PackageValidationIssue[];
}

export interface LocalHealth {
  status: "ok";
  mode: "mode_b_local";
  kb_dir: string;
  courses_count: number;
  documents_count: number;
  notes_count: number;
  chunks_count: number;
  installed_packages_count?: number;
  selected_courses_count?: number;
  vector_backend?: string;
  fts5_enabled?: boolean;
  embedding_model: string;
  embedding_dimension: number;
  embedding_model_status?: "ready" | "not_downloaded" | "downloading" | "failed";
  shared_bridge_configured: boolean;
}

export interface LocalCourse {
  id: string;
  code: string;
  title: string;
  university_name: string | null;
  program_name: string | null;
  academic_year_label: string | null;
  semester_number: number | null;
  semester_label: string | null;
  academic_session: string | null;
  description: string | null;
  document_count: number;
  note_count: number;
  chunk_count: number;
  knowledge_source: "local";
  created_at: string;
}

export interface LocalDocumentItem {
  id: string;
  course_id: string;
  course_code: string;
  title: string;
  original_filename: string;
  content_type: DocumentContentType;
  chunk_count: number;
  file_size_bytes: number;
  sha256_hash: string;
  knowledge_source: "local";
  created_at: string;
}

export interface LocalNoteItem {
  id: string;
  course_id: string;
  course_code: string;
  title: string;
  content_md: string;
  unit_title: string | null;
  topic_title: string | null;
  chunk_count: number;
  knowledge_source: "local";
  created_at: string;
}

export interface LocalQueryResponse {
  course_id: string | null;
  course_code: string | null;
  query: string;
  source: KnowledgeSource;
  sources_searched: Array<"shared" | "local">;
  total_returned: number;
  results: RetrievalResultItem[];
}

export interface LocalStudentProfile {
  student_name?: string | null;
  student_email?: string | null;
  university_slug: string | null;
  university_name: string | null;
  program_code: string | null;
  program_name: string | null;
  degree_type: string | null;
  branch_code: string | null;
  branch_name: string | null;
  admission_batch_year: number | null;
  academic_year_label: string | null;
  current_semester_number: number | null;
  onboarding_completed: boolean;
  updated_at: string | null;
}

export interface SelectedMCPCourse {
  course_id: string;
  course_code: string;
  course_title: string;
  knowledge_source: "shared" | "local";
  selected_at: string;
}

export interface InstalledSharedPackage {
  course_id: string;
  package_id: string;
  course_code: string;
  course_title: string;
  university_slug: string | null;
  university_name: string | null;
  program_code: string | null;
  program_name: string | null;
  branch_code: string | null;
  branch_name: string | null;
  academic_year_label: string | null;
  semester_number: number | null;
  semester_label: string | null;
  academic_session: string | null;
  version_label: string;
  package_mode: "processed" | "full";
  vector_encoding: "float32" | "float16";
  embedding_model: string;
  embedding_dimension: number;
  package_checksum: string;
  archive_path: string | null;
  archive_size_bytes: number;
  documents_count: number;
  chunks_count: number;
  units_count: number;
  topics_count: number;
  selected_for_mcp: boolean;
  has_rollback_backup?: boolean;
  backup_version_label?: string | null;
  installed_at: string;
}

export interface PackageDownloadStatus {
  course_id: string;
  course_code: string;
  course_title: string;
  status: "queued" | "downloading" | "verifying" | "installing" | "downloaded" | "failed";
  bytes_downloaded: number;
  total_bytes: number;
  progress_pct: number;
  resumed_from_bytes: number;
  error_message: string | null;
  updated_at: string;
}

export interface LocalCatalogCourseStatus {
  course_id: string;
  course_code: string;
  course_title: string;
  description: string | null;
  university_slug: string;
  university_name: string;
  program_code: string;
  program_name: string;
  branch_code: string | null;
  branch_name: string | null;
  academic_year_label: string;
  semester_number: number;
  semester_label: string | null;
  academic_session: string | null;
  latest_version_label: string;
  changelog?: string | null;
  package_mode: "processed" | "full";
  vector_encoding: "float32" | "float16";
  archive_size_bytes: number;
  documents_count: number;
  chunks_count: number;
  package_url: string;
  package_status: "available" | "downloaded" | "update_available" | "downloading";
  installed_version_label: string | null;
  selected_for_mcp: boolean;
  personal_documents_count: number;
  personal_notes_count: number;
}

export interface StudyOSCatalogTree {
  schema_version: string;
  catalog_id: string;
  catalog_version: number;
  generated_at: string;
  universities: Array<{
    slug: string;
    name: string;
    programs: Array<{
      code: string;
      name: string;
      degree_type: string | null;
      duration_years: number | null;
      branches: Array<{ code: string; name: string; description: string | null }>;
      academic_years: Array<{
        label: string;
        progression_order: number;
        semesters: Array<{ number: number; label: string }>;
      }>;
    }>;
  }>;
}

export interface AddToMCPResponse {
  course_id: string;
  course_code: string;
  course_title: string;
  already_installed: boolean;
  resumed_from_bytes: number;
  bytes_downloaded: number;
  installed_package: InstalledSharedPackage;
  selected_courses: SelectedMCPCourse[];
}

export interface DownloadAllSelectedResponse {
  total_requested: number;
  succeeded_count: number;
  failed_count: number;
  items: AddToMCPResponse[];
  errors: Record<string, string>;
  selected_courses: SelectedMCPCourse[];
}

export interface ContributorExportResult {
  package_id: string;
  course_code: string;
  version_label: string;
  output_path: string;
  archive_size_bytes: number;
  self_check: {
    valid: boolean;
    documents_count: number;
    chunks_count: number;
    avg_tokens_per_chunk: number;
    embedding_dimension: number;
    embedding_model: string;
    norms_valid: boolean;
    hashes_valid: boolean;
    hits: Array<{
      rank: number;
      document_title: string;
      snippet: string;
      combined_score: number;
    }>;
  };
}

export interface PackageUpdateInfo {
  course_id: string;
  course_code: string;
  course_title: string;
  installed_version_label: string;
  latest_version_label: string;
  installed_checksum: string;
  latest_checksum: string;
  archive_size_bytes: number;
  changelog: string | null;
  has_rollback_backup: boolean;
  backup_version_label: string | null;
}

export interface PackageUpdatesCheckResponse {
  checked_at: string;
  updates_available_count: number;
  updates: PackageUpdateInfo[];
}

export interface PackageUpgradeResponse {
  upgraded_count: number;
  failed_count: number;
  items: AddToMCPResponse[];
  errors: Record<string, string>;
}
