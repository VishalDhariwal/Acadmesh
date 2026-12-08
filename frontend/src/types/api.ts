export interface User {
  id: string;
  university_id: string;
  email: string;
  full_name: string;
  student_roll_no: string | null;
  is_active: boolean;
  is_verified: boolean;
  roles: string[];
  last_login_at: string | null;
  created_at: string;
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
  code: string;
  title: string;
  slug: string;
  description: string | null;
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
  reranker_enabled: boolean;
  reranker_model_name: string;
  active_db_embedding_models: Array<{
    id: string;
    provider: string;
    model_name: string;
    version: string;
    dimension: number;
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
  | "supplementary";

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
