"""Built-in starter academic library for first-run StudyOS Desktop experience."""

from __future__ import annotations

import tempfile
from pathlib import Path

from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageCourseOffering,
    PackageHierarchy,
    PackageTopicEntry,
    PackageUnitEntry,
)
from app.services.catalog_service import publish_static_catalog
from app.services.ml.embeddings import get_desktop_embedding_provider
from app.services.package_service import build_course_package

_STARTER_MARKER = ".starter_v1_ready"


def get_starter_catalog_path(kb_dir: Path) -> Path | None:
    """Return the starter catalog.json path if already initialized."""
    catalog_file = kb_dir / "starter_library" / "catalog.json"
    marker = kb_dir / "starter_library" / _STARTER_MARKER
    if catalog_file.is_file() and marker.is_file():
        return catalog_file
    return None


def ensure_starter_catalog(kb_dir: Path) -> Path:
    """Build and publish a starter university catalog with teacher-prepared courses."""
    existing = get_starter_catalog_path(kb_dir)
    if existing is not None:
        return existing

    starter_root = kb_dir / "starter_library"
    packages_staging = starter_root / "_staging_packages"
    starter_root.mkdir(parents=True, exist_ok=True)
    packages_staging.mkdir(parents=True, exist_ok=True)

    embedder = get_desktop_embedding_provider()

    with tempfile.TemporaryDirectory(prefix="studyos_starter_") as tmp_dir:
        tmp = Path(tmp_dir)

        def _doc(
            name: str,
            text: str,
            content_type: str,
            title: str,
            unit_key: str,
        ) -> LocalDocumentInput:
            p = tmp / name
            p.write_text(text.strip() + "\n", encoding="utf-8")
            return LocalDocumentInput(
                file_path=str(p),
                content_type=content_type,
                title=title,
                unit_key=unit_key,
            )

        # 1. CS301: Data Structures and Algorithms (B.Tech CSE Sem 3)
        dsa_classification = PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="B.Tech",
            degree_type="B.Tech",
            branch_code="CSE",
            branch_name="Computer Science and Engineering",
            admission_batch_year=2025,
            academic_year_label="2026-27",
            semester_number=3,
            course_code="CS301",
            course_title="Data Structures and Algorithms",
            course_description=(
                "Linear data structures, trees, balanced search trees, graphs, "
                "and asymptotic algorithm analysis."
            ),
            version_label="1.0.0",
        )
        dsa_hierarchy = PackageHierarchy(
            units=[
                PackageUnitEntry(unit_key="u1", unit_number=1, title="Linear Data Structures"),
                PackageUnitEntry(unit_key="u2", unit_number=2, title="Trees & Balanced Search"),
                PackageUnitEntry(unit_key="u3", unit_number=3, title="Graphs & Shortest Paths"),
            ],
            topics=[
                PackageTopicEntry(
                    topic_key="t1",
                    unit_key="u1",
                    title="Stacks and Queues",
                    description="LIFO vs FIFO semantics and array/linked implementations.",
                ),
                PackageTopicEntry(
                    topic_key="t2",
                    unit_key="u2",
                    title="Binary Search Trees & AVL Rotations",
                    description="BST invariants, LL/RR/LR/RL rotations, and O(log n) balance.",
                ),
                PackageTopicEntry(
                    topic_key="t3",
                    unit_key="u3",
                    title="BFS, DFS & Dijkstra's Algorithm",
                    description="Graph traversals, greedy relaxation, and min-heap complexity.",
                ),
            ],
        )
        dsa_docs = [
            _doc(
                "cs301_syllabus.txt",
                (
                    "# CS301 Data Structures and Algorithms — Official Syllabus\n"
                    "- Unit 1 (30% Exam Weight): Asymptotic notation (Big-O, Theta, Omega),\n"
                    "  Arrays, Stacks (LIFO), Queues (FIFO), Circular Queues, and Deques.\n"
                    "- Unit 2 (35% Exam Weight): Binary Trees, Binary Search Trees (BST),\n"
                    "  Tree Traversals (Inorder, Preorder, Postorder), AVL Trees & rotations.\n"
                    "- Unit 3 (35% Exam Weight): Graph representations, Breadth-First Search\n"
                    "  (BFS), Depth-First Search (DFS), Topological Sort, Dijkstra's Path.\n"
                    "Exam Pattern: Part A (10 x 2 marks), Part B (5 x 10 marks)."
                ),
                "syllabus",
                "CS301 Official Syllabus",
                "u1",
            ),
            _doc(
                "cs301_stacks_queues.txt",
                (
                    "# Unit 1 Lecture Notes: Stacks and Queues\n"
                    "A Stack follows Last-In, First-Out (LIFO): push and pop happen at the top\n"
                    "in O(1) time. Applications: function call stack, postfix evaluation,\n"
                    "balanced parentheses, and undo history.\n"
                    "A Queue follows First-In, First-Out (FIFO): enqueue happens at the rear\n"
                    "and dequeue at the front in O(1) time (circular buffer or linked list).\n"
                    "Applications: CPU scheduling, BFS level-order traversal, and buffering.\n"
                    "Exam tip: Stack reverses insertion order; Queue preserves arrival order."
                ),
                "lecture_notes",
                "Unit 1: Stacks vs Queues Lecture Notes",
                "u1",
            ),
            _doc(
                "cs301_trees_graphs.txt",
                (
                    "# Unit 2 & 3 Lecture Notes: Trees and Graphs\n"
                    "Binary Search Tree (BST): Left keys < node key < right keys.\n"
                    "Inorder traversal yields sorted order. AVL Trees maintain balance factor\n"
                    "in {-1, 0, 1} using LL, RR, LR, and RL rotations for O(log n) ops.\n"
                    "BFS uses a Queue for unweighted shortest paths in O(V + E).\n"
                    "DFS uses a Stack/recursion for cycle detection and topological sorting.\n"
                    "Dijkstra computes non-negative shortest paths in O((V + E) log V)."
                ),
                "lecture_notes",
                "Unit 2 & 3: Trees and Graph Algorithms",
                "u2",
            ),
            _doc(
                "cs301_pyqs.txt",
                (
                    "# CS301 Previous-Year Exam Questions (PYQs)\n"
                    "Q1 [6 Marks, 2024]: Compare Stack and Queue with respect to ordering\n"
                    "principle, operations, and two real-world applications.\n"
                    "Q2 [8 Marks, 2024]: Insert [30, 20, 40, 10, 25, 5] into an empty AVL\n"
                    "tree and name each rotation performed.\n"
                    "Q3 [10 Marks, 2023]: Trace Dijkstra's algorithm and explain why\n"
                    "negative edge weights break greedy relaxation."
                ),
                "pyq",
                "CS301 Previous-Year Questions",
                "u3",
            ),
        ]
        build_course_package(
            classification=dsa_classification,
            documents=dsa_docs,
            output_path=packages_staging / "cs301-dsa-v1.studyos.zip",
            hierarchy=dsa_hierarchy,
            vector_encoding="float16",
            created_by_name="Prof. A. Sharma",
            created_by_email="asharma@example.edu",
            embedder=embedder,
        )

        # 2. CS302: Operating Systems (B.Tech CSE Sem 3)
        os_classification = PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="B.Tech",
            degree_type="B.Tech",
            branch_code="CSE",
            branch_name="Computer Science and Engineering",
            admission_batch_year=2025,
            academic_year_label="2026-27",
            semester_number=3,
            course_code="CS302",
            course_title="Operating Systems",
            course_description=(
                "Process scheduling, synchronization, deadlocks, and virtual memory."
            ),
            version_label="1.0.0",
        )
        os_hierarchy = PackageHierarchy(
            units=[
                PackageUnitEntry(unit_key="u1", unit_number=1, title="Processes & CPU Scheduling"),
                PackageUnitEntry(
                    unit_key="u2", unit_number=2, title="Deadlocks & Memory Management"
                ),
            ],
        )
        os_docs = [
            _doc(
                "cs302_syllabus.txt",
                (
                    "# CS302 Operating Systems — Official Syllabus\n"
                    "- Unit 1: Process states, PCB, Context Switching, CPU Scheduling\n"
                    "  (FCFS, SJF, SRTF, Round Robin, Priority).\n"
                    "- Unit 2: Mutex, Semaphores, Deadlocks (4 Coffman conditions,\n"
                    "  Banker's Algorithm), Paging, Page Replacement (FIFO, LRU, Optimal)."
                ),
                "syllabus",
                "CS302 Official Syllabus",
                "u1",
            ),
            _doc(
                "cs302_notes.txt",
                (
                    "# CS302 Lecture Notes: Scheduling and Deadlocks\n"
                    "Round Robin gives each ready process a fixed time quantum q, ensuring\n"
                    "fairness and bounded response time for interactive systems.\n"
                    "Deadlock requires all four Coffman conditions: Mutual Exclusion,\n"
                    "Hold and Wait, No Preemption, and Circular Wait.\n"
                    "Virtual Memory Paging maps pages to frames; LRU approximates Optimal\n"
                    "page replacement using recent access history."
                ),
                "lecture_notes",
                "CS302 Scheduling, Deadlocks & Paging Notes",
                "u2",
            ),
            _doc(
                "cs302_pyqs.txt",
                (
                    "# CS302 Previous-Year Exam Questions (PYQs)\n"
                    "Q1 [8 Marks, 2024]: State the four necessary conditions for deadlock\n"
                    "and explain how Banker's algorithm avoids unsafe states.\n"
                    "Q2 [6 Marks, 2023]: Compare FCFS, SJF, and Round Robin scheduling\n"
                    "with respect to starvation and average waiting time."
                ),
                "pyq",
                "CS302 Previous-Year Questions",
                "u2",
            ),
        ]
        build_course_package(
            classification=os_classification,
            documents=os_docs,
            output_path=packages_staging / "cs302-os-v1.studyos.zip",
            hierarchy=os_hierarchy,
            vector_encoding="float16",
            created_by_name="Prof. R. Verma",
            created_by_email="rverma@example.edu",
            embedder=embedder,
        )

        # 3. CS303: Database Management Systems (Offered to CSE Sem 3 AND AI-ML Sem 5)
        dbms_classification = PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="B.Tech",
            degree_type="B.Tech",
            branch_code="CSE",
            branch_name="Computer Science and Engineering",
            admission_batch_year=2025,
            academic_year_label="2026-27",
            semester_number=3,
            course_code="CS303",
            course_title="Database Management Systems",
            course_description=(
                "Relational algebra, SQL, normalization (1NF-BCNF), B+ trees, and ACID."
            ),
            version_label="1.0.0",
            offerings=[
                PackageCourseOffering(
                    program_code="BTECH",
                    program_name="B.Tech",
                    degree_type="B.Tech",
                    branch_code="CSE",
                    branch_name="Computer Science and Engineering",
                    admission_batch_year=2025,
                    academic_year_label="2026-27",
                    semester_number=3,
                ),
                PackageCourseOffering(
                    program_code="BTECH",
                    program_name="B.Tech",
                    degree_type="B.Tech",
                    branch_code="AI-ML",
                    branch_name="Artificial Intelligence & Machine Learning",
                    admission_batch_year=2025,
                    academic_year_label="2026-27",
                    semester_number=5,
                ),
            ],
        )
        dbms_docs = [
            _doc(
                "cs303_syllabus.txt",
                (
                    "# CS303 Database Management Systems — Official Syllabus\n"
                    "- Unit 1: ER Diagrams, Relational Model, SQL Joins & Aggregations.\n"
                    "- Unit 2: Functional Dependencies, 1NF, 2NF, 3NF, BCNF.\n"
                    "- Unit 3: B+ Tree Indexing, Transaction ACID Properties,\n"
                    "  Conflict Serializability, Two-Phase Locking (2PL)."
                ),
                "syllabus",
                "CS303 Official Syllabus",
                "u1",
            ),
            _doc(
                "cs303_notes.txt",
                (
                    "# CS303 Lecture Notes: Normalization and Transactions\n"
                    "A relation is in BCNF if for every non-trivial functional dependency\n"
                    "X -> Y, X is a superkey. B+ Trees store data pointers in linked leaves\n"
                    "supporting O(log n) lookups and fast range scans.\n"
                    "ACID stands for Atomicity, Consistency, Isolation, and Durability.\n"
                    "Strict 2PL guarantees conflict-serializable and cascadeless schedules."
                ),
                "lecture_notes",
                "CS303 Normalization & ACID Notes",
                "u1",
            ),
            _doc(
                "cs303_pyqs.txt",
                (
                    "# CS303 Previous-Year Exam Questions (PYQs)\n"
                    "Q1 [8 Marks, 2024]: Differentiate between 3NF and BCNF with an\n"
                    "example relation that is in 3NF but not BCNF.\n"
                    "Q2 [6 Marks, 2023]: Explain how Strict Two-Phase Locking prevents\n"
                    "dirty reads and ensures serializability."
                ),
                "pyq",
                "CS303 Previous-Year Questions",
                "u1",
            ),
        ]
        build_course_package(
            classification=dbms_classification,
            documents=dbms_docs,
            output_path=packages_staging / "cs303-dbms-v1.studyos.zip",
            vector_encoding="float16",
            created_by_name="Prof. N. Iyer",
            created_by_email="niyer@example.edu",
            embedder=embedder,
        )

        # 4. AI501: Machine Learning (B.Tech AI-ML Sem 5)
        ml_classification = PackageAcademicClassification(
            university_slug="example-university",
            university_name="Example University",
            program_code="BTECH",
            program_name="B.Tech",
            degree_type="B.Tech",
            branch_code="AI-ML",
            branch_name="Artificial Intelligence & Machine Learning",
            admission_batch_year=2025,
            academic_year_label="2026-27",
            semester_number=5,
            course_code="AI501",
            course_title="Machine Learning",
            course_description=(
                "Supervised learning, bias-variance tradeoff, regularization, "
                "SVMs, and evaluation metrics."
            ),
            version_label="1.0.0",
        )
        ml_docs = [
            _doc(
                "ai501_syllabus.txt",
                (
                    "# AI501 Machine Learning — Official Syllabus\n"
                    "- Unit 1: Linear Regression, Gradient Descent, Bias-Variance\n"
                    "  Tradeoff, L1 (Lasso) and L2 (Ridge) Regularization.\n"
                    "- Unit 2: Logistic Regression, Decision Trees, Random Forests,\n"
                    "  Support Vector Machines (SVM), Precision/Recall/F1/ROC-AUC."
                ),
                "syllabus",
                "AI501 Official Syllabus",
                "u1",
            ),
            _doc(
                "ai501_notes.txt",
                (
                    "# AI501 Lecture Notes: Generalization and Evaluation\n"
                    "Generalization error decomposes into Bias^2 + Variance + Noise.\n"
                    "L2 (Ridge) shrinks weights smoothly to reduce variance; L1 (Lasso)\n"
                    "drives irrelevant weights to zero for feature selection.\n"
                    "For imbalanced datasets, prefer Precision, Recall, F1, and PR-AUC."
                ),
                "lecture_notes",
                "AI501 Bias-Variance & Metrics Notes",
                "u1",
            ),
            _doc(
                "ai501_pyqs.txt",
                (
                    "# AI501 Previous-Year Exam Questions (PYQs)\n"
                    "Q1 [8 Marks, 2024]: Explain the bias-variance tradeoff and how\n"
                    "L1/L2 regularization affects model complexity.\n"
                    "Q2 [6 Marks, 2023]: Why is F1-score preferred over accuracy for\n"
                    "imbalanced classification?"
                ),
                "pyq",
                "AI501 Previous-Year Questions",
                "u1",
            ),
        ]
        build_course_package(
            classification=ml_classification,
            documents=ml_docs,
            output_path=packages_staging / "ai501-ml-v1.studyos.zip",
            vector_encoding="float16",
            created_by_name="Prof. K. Menon",
            created_by_email="kmenon@example.edu",
            embedder=embedder,
        )

    publish_static_catalog(
        package_paths=sorted(packages_staging.glob("*.studyos.zip")),
        output_dir=starter_root,
        catalog_id="studyos-starter",
    )
    (starter_root / _STARTER_MARKER).write_text("v1\n", encoding="utf-8")
    return starter_root / "catalog.json"
