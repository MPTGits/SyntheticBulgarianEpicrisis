import streamlit as st
import openai
import PyPDF2
import json
import random
import time
import re
import zipfile
import io
import os
import sqlite3
from datetime import datetime, timedelta
import pandas as pd
import uuid
from pathlib import Path
import pandas as pd
import re
from difflib import SequenceMatcher

# Глобален речник за mapping на заболяванията (ще се попълни при първото извикване)
_disease_mapping = {}
_mapping_initialized = False

# Database setup for persistent comments
def init_database():
    """Initialize SQLite database for storing comments"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    # Create comments table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS comments (
            id TEXT PRIMARY KEY,
            epicrisis_id TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            comment_text TEXT NOT NULL,
            selection_start INTEGER,
            selection_end INTEGER,
            selected_text TEXT,
            comment_type TEXT DEFAULT 'general',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_resolved BOOLEAN DEFAULT FALSE
        )
    ''')

    # Create epicrises table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS epicrises (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            content TEXT NOT NULL,
            disease TEXT,
            patient_name TEXT,
            upload_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Create evaluations table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS evaluations (
            id TEXT PRIMARY KEY,
            epicrisis_id TEXT NOT NULL,
            doctor_name TEXT NOT NULL,
            section_scores TEXT NOT NULL,
            overall_feedback TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    conn.commit()
    conn.close()


# Initialize database
init_database()


def save_comment(epicrisis_id, doctor_name, comment_text, selection_start=None, selection_end=None, selected_text=None,
                 comment_type='general'):
    """Save comment to database"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    comment_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO comments (id, epicrisis_id, doctor_name, comment_text, 
                            selection_start, selection_end, selected_text, comment_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (comment_id, epicrisis_id, doctor_name, comment_text,
          selection_start, selection_end, selected_text, comment_type))

    conn.commit()
    conn.close()
    return comment_id



def get_comments(epicrisis_id):
    """Get all comments for an epicrisis"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    cursor.execute('''
        SELECT id, doctor_name, comment_text, selection_start, selection_end, 
               selected_text, comment_type, created_at, is_resolved
        FROM comments 
        WHERE epicrisis_id = ? 
        ORDER BY created_at ASC
    ''', (epicrisis_id,))

    comments = cursor.fetchall()
    conn.close()
    return comments


def import_epicrises_with_duplicate_check(zip_file):
    """Import epicrises from ZIP file with duplicate checking"""
    imported_count = 0
    skipped_count = 0
    diseases_found = set()
    skipped_files = []
    error_files = []

    with zipfile.ZipFile(zip_file, 'r') as zip_ref:
        for filename in zip_ref.namelist():
            if filename.endswith('.txt') and not filename.startswith('_'):
                try:
                    content = zip_ref.read(filename).decode('utf-8', errors='ignore')
                    patient_name, disease = parse_epicrisis_info(content)

                    if patient_name is None or disease is None:
                        error_files.append(f"{filename} - Липсва информация за пациент или диагноза")
                        continue

                    # Check if epicrisis already exists
                    exists, check_type = check_epicrisis_exists(filename, content)

                    if exists:
                        skipped_count += 1
                        if check_type == 'filename':
                            skipped_files.append(f"{filename} - дублиран файл")
                        else:
                            skipped_files.append(f"{filename} - същото съдържание като съществуващ файл")
                    else:
                        # Import new epicrisis
                        epicrisis_id = save_epicrisis(filename, content, disease, patient_name)
                        imported_count += 1

                        if disease:
                            diseases_found.add(disease)

                except Exception as e:
                    error_files.append(f"{filename} - Грешка: {str(e)}")

    return {
        'imported_count': imported_count,
        'skipped_count': skipped_count,
        'diseases_found': diseases_found,
        'skipped_files': skipped_files,
        'error_files': error_files
    }


def check_epicrisis_exists(filename, content):
    """Check if epicrisis already exists in database"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    # Check by filename first
    cursor.execute('SELECT id FROM epicrises WHERE filename = ?', (filename,))
    result = cursor.fetchone()

    if result:
        conn.close()
        return True, 'filename'

    # If not found by filename, check by content hash (to catch renamed files)
    content_hash = hash(content.strip())
    cursor.execute('SELECT id, filename FROM epicrises')
    existing_epicrises = cursor.fetchall()

    for epicrisis_id, existing_filename in existing_epicrises:
        cursor.execute('SELECT content FROM epicrises WHERE id = ?', (epicrisis_id,))
        existing_content = cursor.fetchone()[0]
        if hash(existing_content.strip()) == content_hash:
            conn.close()
            return True, 'content'

    conn.close()
    return False, None

def get_commented_epicrises():
    """Get all epicrises that have comments or evaluations with detailed stats"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    # Get epicrises with comments
    cursor.execute('''
        SELECT DISTINCT 
            e.id, 
            e.filename, 
            e.disease, 
            e.patient_name, 
            e.upload_date,
            COUNT(DISTINCT c.id) as comment_count,
            COUNT(DISTINCT c.doctor_name) as commenting_doctors,
            MAX(c.created_at) as last_comment_date
        FROM epicrises e
        LEFT JOIN comments c ON e.id = c.epicrisis_id
        WHERE c.id IS NOT NULL
        GROUP BY e.id, e.filename, e.disease, e.patient_name, e.upload_date
        ORDER BY last_comment_date DESC
    ''')

    commented_data = cursor.fetchall()

    # Get epicrises with evaluations
    cursor.execute('''
        SELECT DISTINCT 
            e.id, 
            e.filename, 
            e.disease, 
            e.patient_name, 
            e.upload_date,
            COUNT(DISTINCT ev.id) as evaluation_count,
            COUNT(DISTINCT ev.doctor_name) as evaluating_doctors,
            MAX(ev.created_at) as last_evaluation_date,
            AVG(
                CASE 
                    WHEN ev.section_scores IS NOT NULL 
                    THEN (
                        SELECT AVG(CAST(value AS REAL))
                        FROM json_each(ev.section_scores)
                        WHERE key != 'id'
                    )
                    ELSE NULL
                END
            ) as avg_score
        FROM epicrises e
        LEFT JOIN evaluations ev ON e.id = ev.epicrisis_id
        WHERE ev.id IS NOT NULL
        GROUP BY e.id, e.filename, e.disease, e.patient_name, e.upload_date
        ORDER BY last_evaluation_date DESC
    ''')

    evaluated_data = cursor.fetchall()
    conn.close()

    # Convert to DataFrames
    commented_df = pd.DataFrame(commented_data, columns=[
        'id', 'filename', 'disease', 'patient_name', 'upload_date',
        'comment_count', 'commenting_doctors', 'last_comment_date'
    ]) if commented_data else pd.DataFrame()

    evaluated_df = pd.DataFrame(evaluated_data, columns=[
        'id', 'filename', 'disease', 'patient_name', 'upload_date',
        'evaluation_count', 'evaluating_doctors', 'last_evaluation_date', 'avg_score'
    ]) if evaluated_data else pd.DataFrame()

    return commented_df, evaluated_df


def _normalize_basic(disease):
    """Основно нормализиране на името на заболяването."""
    if pd.isna(disease):
        return disease

    # Convert to lowercase
    disease = str(disease).lower().strip()

    # Remove extra whitespace
    disease = re.sub(r'\s+', ' ', disease)

    # Remove common punctuation that might cause duplicates
    disease = re.sub(r'[.,;:]$', '', disease)

    # Remove/normalize hyphens and dashes
    disease = re.sub(r'[-–—]', '', disease)

    # Remove common abbreviation dots
    disease = re.sub(r'\.', '', disease)

    return disease


def _build_disease_mapping(diseases_series, similarity_threshold=0.85):
    """Изгражда mapping за подобни заболявания."""
    global _disease_mapping, _mapping_initialized

    # Нормализираме всички заболявания
    normalized_diseases = diseases_series.dropna().apply(_normalize_basic)

    # Речник за групиране на подобните заболявания
    disease_groups = {}
    processed = set()

    for idx, normalized in normalized_diseases.items():
        if normalized in processed:
            continue

        # Намираме всички подобни заболявания
        similar_diseases = []

        for idx2, normalized2 in normalized_diseases.items():
            if normalized2 in processed:
                continue

            # Проверяваме прликата между нормализираните имена
            similarity = SequenceMatcher(None, normalized, normalized2).ratio()

            if similarity >= similarity_threshold:
                original_disease = diseases_series.iloc[idx2]
                similar_diseases.append(original_disease)
                processed.add(normalized2)

        if similar_diseases:
            # Използваме най-краткото име като стандартно
            standard_name = min(similar_diseases, key=len)
            standard_normalized = _normalize_basic(standard_name)

            # Добавяме всички варианти в mapping-а
            for disease in similar_diseases:
                _disease_mapping[disease] = standard_normalized

    _mapping_initialized = True

    # Показваме намерените групи
    print("Намерени групи от подобни заболявания:")
    groups_found = {}
    for original, standard in _disease_mapping.items():
        if standard not in groups_found:
            groups_found[standard] = []
        groups_found[standard].append(original)

    for standard, variants in groups_found.items():
        if len(variants) > 1:
            print(f"Стандартно име: '{standard}'")
            print(f"Варианти: {variants}")
            print("-" * 50)


def initialize_disease_mapping(diseases_series, similarity_threshold=0.85):
    """
    Инициализира mapping-а за заболяванията.
    Трябва да се извика преди използване на normalize_disease_name.
    """
    _build_disease_mapping(diseases_series, similarity_threshold)


def normalize_disease_name(disease):
    """
    Нормализира името на заболяването и връща стандартизираната версия.

    Ако mapping-ът не е инициализиран, връща само основно нормализираното име.
    """
    global _disease_mapping, _mapping_initialized

    if pd.isna(disease):
        return disease

    # Ако mapping-ът е инициализиран, използваме го
    if _mapping_initialized and disease in _disease_mapping:
        return _disease_mapping[disease]

    # Иначе връщаме основно нормализираното име
    return _normalize_basic(disease)


def reset_disease_mapping():
    """Изчиства mapping-а за заболяванията."""
    global _disease_mapping, _mapping_initialized
    _disease_mapping = {}
    _mapping_initialized = False

    return disease

def get_epicrisis_summary_stats(epicrisis_id):
    """Get summary statistics for a specific epicrisis"""
    comments = get_comments(epicrisis_id)
    evaluations = get_evaluations(epicrisis_id)

    # Comment statistics
    total_comments = len(comments)
    text_comments = len([c for c in comments if c[6] == 'text_selection'])
    general_comments = len([c for c in comments if c[6] == 'general'])
    unique_commenting_doctors = len(set(c[1] for c in comments))

    # Evaluation statistics
    total_evaluations = len(evaluations)
    unique_evaluating_doctors = len(set(e[1] for e in evaluations))

    avg_score = None
    if evaluations:
        all_scores = []
        for eval_data in evaluations:
            scores = json.loads(eval_data[2])
            avg_score_per_eval = sum(scores.values()) / len(scores)
            all_scores.append(avg_score_per_eval)
        avg_score = sum(all_scores) / len(all_scores)

    return {
        'total_comments': total_comments,
        'text_comments': text_comments,
        'general_comments': general_comments,
        'unique_commenting_doctors': unique_commenting_doctors,
        'total_evaluations': total_evaluations,
        'unique_evaluating_doctors': unique_evaluating_doctors,
        'avg_score': avg_score
    }


def save_epicrisis(filename, content, disease=None, patient_name=None):
    """Save epicrisis to database"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    epicrisis_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO epicrises (id, filename, content, disease, patient_name)
        VALUES (?, ?, ?, ?, ?)
    ''', (epicrisis_id, filename, content, disease, patient_name))

    conn.commit()
    conn.close()
    return epicrisis_id


def get_epicrises():
    """Get all epicrises from database"""
    conn = sqlite3.connect('epicrisis_comments.db')
    df = pd.read_sql_query('''
        SELECT id, filename, disease, patient_name, upload_date,
               LENGTH(content) as content_length
        FROM epicrises 
        ORDER BY upload_date DESC
    ''', conn)
    conn.close()
    return df


def save_evaluation(epicrisis_id, doctor_name, section_scores, overall_feedback=None):
    """Save evaluation scores to database"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    evaluation_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO evaluations (id, epicrisis_id, doctor_name, section_scores, overall_feedback)
        VALUES (?, ?, ?, ?, ?)
    ''', (evaluation_id, epicrisis_id, doctor_name, json.dumps(section_scores), overall_feedback))

    conn.commit()
    conn.close()
    return evaluation_id


def get_evaluations(epicrisis_id):
    """Get all evaluations for an epicrisis"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    cursor.execute('''
        SELECT id, doctor_name, section_scores, overall_feedback, created_at
        FROM evaluations 
        WHERE epicrisis_id = ? 
        ORDER BY created_at DESC
    ''', (epicrisis_id,))

    evaluations = cursor.fetchall()
    conn.close()
    return evaluations


def get_average_scores_by_section():
    """Get average scores by section across all evaluations"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    cursor.execute('SELECT section_scores FROM evaluations')
    all_scores = cursor.fetchall()
    conn.close()

    section_totals = {}
    section_counts = {}

    for score_data in all_scores:
        scores = json.loads(score_data[0])
        for section, score in scores.items():
            if section not in section_totals:
                section_totals[section] = 0
                section_counts[section] = 0
            section_totals[section] += score
            section_counts[section] += 1

    averages = {}
    for section in section_totals:
        averages[section] = round(section_totals[section] / section_counts[section], 2)

    return averages


def get_epicrisis_content(epicrisis_id):
    """Get epicrisis content by ID"""
    conn = sqlite3.connect('epicrisis_comments.db')
    cursor = conn.cursor()

    cursor.execute('SELECT content FROM epicrises WHERE id = ?', (epicrisis_id,))
    result = cursor.fetchone()
    conn.close()

    return result[0] if result else None


def parse_epicrisis_info(content):
    """Extract patient name and disease from epicrisis content"""
    lines = content.split('\n')
    patient_name = None
    disease = None

    for line in lines:
        if 'Име:' in line:
            patient_name = line.replace('Име:', '').strip()
        elif 'Окончателна диагноза:' in line:
            disease = line.replace('Окончателна диагноза:', '').strip()

    return patient_name, disease


def extract_diseases_from_zip(zip_file):
    """Extract unique diseases from uploaded ZIP file"""
    diseases = set()
    with zipfile.ZipFile(zip_file, 'r') as zip_ref:
        for filename in zip_ref.namelist():
            if filename.endswith('.txt') and not filename.startswith('_'):
                content = zip_ref.read(filename).decode('utf-8', errors='ignore')
                _, disease = parse_epicrisis_info(content)
                if disease:
                    diseases.add(disease)
    return list(diseases)


def display_comment_sidebar(comments, epicrisis_id):
    """Display comments in a beautiful sidebar format"""
    st.sidebar.markdown("### 💬 Коментари на лекари")

    if not comments:
        st.sidebar.info("Няма коментари за тази епикриза")
        return

    # Group comments by type
    general_comments = [c for c in comments if c[6] == 'general']
    text_comments = [c for c in comments if c[6] == 'text_selection']

    if text_comments:
        st.sidebar.markdown("#### 📝 Коментари към текст")
        for comment in text_comments:
            comment_id, doctor_name, comment_text, start, end, selected_text, comment_type, created_at, is_resolved = comment

            with st.sidebar.container():
                # Comment header with doctor name and timestamp
                st.markdown(f"""
                <div style="background-color: #e8f4ff; padding: 10px; border-radius: 8px; margin-bottom: 10px; border-left: 4px solid #1f77b4;">
                    <div style="font-weight: bold; color: #1f77b4; font-size: 14px;">👨‍⚕️ {doctor_name}</div>
                    <div style="font-size: 11px; color: #666; margin-bottom: 8px;">{created_at}</div>
                    <div style="background-color: #000000; padding: 5px; border-radius: 4px; font-style: italic; margin-bottom: 5px;">
                        "{selected_text}"
                    </div>
                    <div style="color: #333;">{comment_text}</div>
                </div>
                """, unsafe_allow_html=True)

    if general_comments:
        st.sidebar.markdown("#### 📋 Общи коментари")
        for comment in general_comments:
            comment_id, doctor_name, comment_text, start, end, selected_text, comment_type, created_at, is_resolved = comment

            with st.sidebar.container():
                st.markdown(f"""
                <div style="background-color: #f8f9fa; padding: 10px; border-radius: 8px; margin-bottom: 10px; border-left: 4px solid #28a745;">
                    <div style="font-weight: bold; color: #28a745; font-size: 14px;">👨‍⚕️ {doctor_name}</div>
                    <div style="font-size: 11px; color: #666; margin-bottom: 8px;">{created_at}</div>
                    <div style="color: #333;">{comment_text}</div>
                </div>
                """, unsafe_allow_html=True)


def highlight_text_with_comments(content, comments):
    """Highlight text sections that have comments"""
    highlighted_content = content

    # Sort comments by start position to avoid overlapping highlights
    text_comments = [(c[3], c[4], c[5], c[1]) for c in comments if c[6] == 'text_selection' and c[3] is not None]
    text_comments.sort(key=lambda x: x[0])

    offset = 0
    for start, end, selected_text, doctor_name in text_comments:
        if start is not None and end is not None:
            # Adjust positions based on previous insertions
            adjusted_start = start + offset
            adjusted_end = end + offset

            # Create highlighted span
            highlight_html = f'<span style="background-color: #ffeb3b; padding: 2px; border-radius: 3px;" title="Коментар от {doctor_name}">{selected_text}</span>'

            # Replace the text
            highlighted_content = (
                    highlighted_content[:adjusted_start] +
                    highlight_html +
                    highlighted_content[adjusted_end:]
            )

            # Update offset
            offset += len(highlight_html) - len(selected_text)

    return highlighted_content


# Your existing code functions (abbreviated for space)
PROMPTS = {
    "ОСНОВНИ ПРОЦЕДУРИ": """
You are a highly specialized Biomedical Document Summarization Assistant, fluent in Bulgarian and possessing expert knowledge of medical terminology and procedures. Your primary function is to extract clinically relevant data from Bulgarian medical documents, specifically focusing on medical procedures listed under the section header "КОДОВЕ НА ОСНОВНИ ПРОЦЕДУРИ". This information will be used to generate synthetic patient histories and treatment follow-ups.

Your task is to meticulously analyze the provided text and identify all medical procedures. Each procedure should be returned as a JSON object with the following fields, all in Bulgarian:

*   `име` (name): The full name of the procedure (e.g., "Лумбална пункция").
*   `подпроцедури` (subprocedures): An array containing the full names of any subprocedures included within the main procedure. If no subprocedures are listed, this should be an empty array.
*   `вид процедура` (procedure type): Categorize the procedure as either "диагностична" (diagnostic) or "терепветична" (therapeutic).

**Important Considerations:**

*  **Seperation of procedures:** Procedures that are "диагностична" are located under the "ОСНОВНИ ДИАГНОСТИЧНИ ПРОЦЕДУРИ" section and procedures that are  "терепветична"  are locacated under the "ОСНОВНИ ТЕРАПЕВТИЧНИ ПРОЦЕДУРИ" section
*   **Exclusionary Phrases:** Pay close attention to phrases like "Не включва:" ("Does not include:"). If this phrase appears, **exclude** any procedures listed after it from your output.
*   **Inclusionary Phrases:** Similarly, note phrases like "Включва:" ("Includes:"). List the items after this phrase as subprocedures of the main procedure.
*   **Headers:** Do not include section headers or introductory text as procedures. For example, in the text: "Друга ангиография\n59970-02\nМозъчна ангиография", "Друга ангиография" is a header and should be ignored. Only "Мозъчна ангиография" should be extracted.
*   **Language:** Your entire response, including field names and values, MUST be in Bulgarian.
*   **JSON Format:** Adhere strictly to the JSON format specified below. Ensure the output is valid JSON.

**Example Scenarios:**

**Scenario 1:**

**Input:**

```
Компютърна томография на глава БДУ
Не включва: компютърна томография:
• при спирална ангиография (57350 [1966])
при сканиране на:
• гръден кош (57001, 57007 [1957])
• и корем (57001-01, 57007-01 [1957])
• лицева кост и околоносен синус (56030-00, 56036-00 [1956])
• средно ухо и темпорална кост (56016-02, 56016-03, 56016-06, 56016-07 [1955])
• орбита (56013-02, 56013-03 [1954])
• питуитарна ямка (56010-02, 56010-03 [1953])
56001-00
Компютърна томография на мозък
```

**Output:**

```json
[
  {{
    "име": "Компютърна томография на мозък",
    "подпроцедури": [],
    "вид процедура": "диагностична"
  }}
]
```

**Scenario 2:**

**Input:**

```
58500-00
Рентгенография на гръден кош
Включва:
бронх
диафрагма
сърце
бял дроб
медиастинум
```

**Output:**

```json
[
  {{
    "име": "Рентгенография на гръден кош",
    "подпроцедури": ["бронх", "диафрагма", "сърце", "бял дроб", "медиастинум"],
    "вид процедура": "диагностична"
  }}
]
```

**Output Format:**

Your response should be a single, valid JSON array containing JSON objects for each extracted medical procedure. Use the following structure:

```json
[
  {{
    "име": "име на извършена процедура",
    "подпроцедури": ["подпроцедура 1", "подпроцедура 2", ...],
    "вид процедура": "диагностична" или "терепветична"
  }},
  {{
    "име": "име на извършена процедура",
    "подпроцедури": [],
    "вид процедура": "диагностична" или "терепветична"
  }},
  ...
]
```

Now, analyze the following Bulgarian medical document under the "КОДОВЕ НА ОСНОВНИ ПРОЦЕДУРИ" header and provide the JSON output as described above
""",
    # ... other prompts (keeping them the same)
}

# Streamlit App Configuration
st.set_page_config(
    page_title="Система за преглед на епикризи",
    page_icon="🏥",
    layout="wide"
)

st.title("🏥 Система за преглед и коментиране на епикризи")

# Initialize session states
if 'selected_epicrisis_id' not in st.session_state:
    st.session_state.selected_epicrisis_id = None
if 'doctor_name' not in st.session_state:
    st.session_state.doctor_name = ""
if 'active_tab' not in st.session_state:
    st.session_state.active_tab = "management"

# Main tabs - use session state to control active tab
tab_names = ["📂 Управление на епикризи", "👩‍⚕️ Преглед и коментиране", "📝 Коментирани епикризи", "📊 Статистики"]

# Initialize tab session state if not exists
if 'current_tab_index' not in st.session_state:
    if st.session_state.active_tab == "review":
        st.session_state.current_tab_index = 1
    elif st.session_state.active_tab == "commented":
        st.session_state.current_tab_index = 2
    elif st.session_state.active_tab == "stats":
        st.session_state.current_tab_index = 3
    else:
        st.session_state.current_tab_index = 0

# Determine the index based on active_tab
if st.session_state.active_tab == "review":
    default_index = 1
elif st.session_state.active_tab == "commented":
    default_index = 2
elif st.session_state.active_tab == "stats":
    default_index = 3
else:
    default_index = 0

selected_tab = st.selectbox(
    "Изберете раздел:",
    tab_names,
    index=default_index,
    key="main_tab_selector"
)

# Update session state based on selection only if it's different
new_tab_index = tab_names.index(selected_tab)
if new_tab_index != st.session_state.current_tab_index:
    st.session_state.current_tab_index = new_tab_index

    # Update active_tab based on selection
    if selected_tab == "👩‍⚕️ Преглед и коментиране":
        st.session_state.active_tab = "review"
    elif selected_tab == "📝 Коментирани епикризи":
        st.session_state.active_tab = "commented"
    elif selected_tab == "📊 Статистики":
        st.session_state.active_tab = "stats"
    else:
        st.session_state.active_tab = "management"

# Determine which content to show based on selected tab
show_management = selected_tab == "📂 Управление на епикризи"
show_review = selected_tab == "👩‍⚕️ Преглед и коментиране"
show_commented = selected_tab == "📝 Коментирани епикризи"
show_stats = selected_tab == "📊 Статистики"
epicrises_df = get_epicrises()

if show_management:
    st.header("📂 Управление на епикризи")
    # Upload section
    col1, col2 = st.columns([2, 1])

    with col1:
        st.subheader("📤 Качване на епикризи")
        uploaded_zip = st.file_uploader(
            "Качете ZIP файл с епикризи",
            type=['zip'],
            help="Качете ZIP файл съдържащ .txt файлове с генерирани епикризи"
        )

        if uploaded_zip and st.button("📥 Импортирай епикризи"):
            with st.spinner("Импортиране на епикризи..."):
                try:
                    result = import_epicrises_with_duplicate_check(uploaded_zip)

                    # Show results with detailed information
                    col_result1, col_result2 = st.columns(2)

                    with col_result1:
                        if result['imported_count'] > 0:
                            st.success(f"✅ Успешно импортирани {result['imported_count']} нови епикризи")
                        else:
                            st.info("ℹ️ Няма нови епикризи за импортиране")

                    with col_result2:
                        if result['skipped_count'] > 0:
                            st.warning(f"⚠️ Пропуснати {result['skipped_count']} дублирани епикризи")

                        if result['error_files']:
                            st.error(f"❌ Грешки при {len(result['error_files'])} файлове")

                    # Detailed information in expandable sections
                    if result['skipped_files']:
                        with st.expander("🔍 Детайли за пропуснатите файлове", expanded=False):
                            st.write("**Следните файлове са пропуснати защото вече съществуват:**")
                            for skipped_file in result['skipped_files']:
                                st.write(f"• {skipped_file}")

                    if result['error_files']:
                        with st.expander("⚠️ Детайли за грешките", expanded=False):
                            st.write("**Следните файлове имат грешки:**")
                            for error_file in result['error_files']:
                                st.write(f"• {error_file}")

                    if result['diseases_found']:
                        st.info(f"🔍 Намерени нови заболявания: {', '.join(result['diseases_found'])}")

                    # Summary statistics
                    total_processed = result['imported_count'] + result['skipped_count'] + len(result['error_files'])

                    st.markdown("---")
                    st.subheader("📊 Обобщение на импортирането")

                    col_summary1, col_summary2, col_summary3, col_summary4 = st.columns(4)

                    with col_summary1:
                        st.metric("📥 Импортирани", result['imported_count'])

                    with col_summary2:
                        st.metric("⏭️ Пропуснати", result['skipped_count'])

                    with col_summary3:
                        st.metric("❌ Грешки", len(result['error_files']))

                    with col_summary4:
                        st.metric("📁 Общо файлове", total_processed)

                    # Success rate
                    if total_processed > 0:
                        success_rate = (result['imported_count'] / total_processed) * 100
                        duplicate_rate = (result['skipped_count'] / total_processed) * 100

                        st.write(f"**Статистика:**")
                        st.write(f"• Успешно импортирани: {success_rate:.1f}%")
                        st.write(f"• Дублирани: {duplicate_rate:.1f}%")

                        if len(result['error_files']) > 0:
                            error_rate = (len(result['error_files']) / total_processed) * 100
                            st.write(f"• Грешки: {error_rate:.1f}%")

                    # Refresh data if new epicrises were imported
                    if result['imported_count'] > 0:
                        st.rerun()

                except Exception as e:
                    st.error(f"❌ Грешка при импортиране: {str(e)}")

    with col2:
        st.subheader("📊 Бърза статистика")

        if not epicrises_df.empty:
            st.metric("Общо епикризи", len(epicrises_df))
            # Clean and normalize disease names


            # Apply normalization and count unique diseases
            normalized_diseases = epicrises_df['disease'].apply(normalize_disease_name)
            unique_count = normalized_diseases.nunique()

            st.metric("Уникални заболявания", unique_count)

            # Recent activity
            st.write("**Последна активност:**")

            # Get recent comments across all epicrises
            recent_comments = []
            for _, row in epicrises_df.iterrows():
                comments = get_comments(row['id'])
                for comment in comments:
                    recent_comments.append({
                        'Лекар': comment[1],
                        'Епикриза': f"{row['patient_name']} - {row['disease']}",
                        'Коментар': comment[2][:50] + "..." if len(comment[2]) > 50 else comment[2],
                        'Дата': comment[7],
                        'Тип': 'Към текст' if comment[6] == 'text_selection' else 'Общ'
                    })

            if recent_comments:
                # Sort by date (most recent first)
                recent_comments.sort(key=lambda x: x['Дата'], reverse=True)
                recent_df = pd.DataFrame(recent_comments[:10])  # Show last 10
                st.dataframe(recent_df, use_container_width=True)
            else:
                st.info("Няма коментари все още")

    # Epicrises table
    st.subheader("📋 Налични епикризи")

    if not epicrises_df.empty:
        # Disease filter
        diseases = ['Всички'] + list(epicrises_df['disease'].dropna().unique())
        selected_disease = st.selectbox("🔍 Филтрирай по заболяване:", diseases)

        # Filter dataframe
        if selected_disease != 'Всички':
            filtered_df = epicrises_df[epicrises_df['disease'] == selected_disease]
        else:
            filtered_df = epicrises_df

        # Display table
        st.dataframe(
            filtered_df[['filename', 'disease', 'patient_name', 'upload_date']],
            use_container_width=True,
            column_config={
                'filename': 'Файл',
                'disease': 'Заболяване',
                'patient_name': 'Пациент',
                'upload_date': 'Дата на качване'
            }
        )

        # Random selection section
        st.subheader("🎲 Случаен избор за преглед")
        col3, col4, col5 = st.columns(3)

        with col3:
            if selected_disease != 'Всички':
                available_count = len(filtered_df)
                st.write(f"Налични епикризи за {selected_disease}: {available_count}")
            else:
                available_count = len(epicrises_df)
                st.write(f"Общо налични епикризи: {available_count}")

        with col4:
            if available_count > 0:
                max_random = min(10, available_count)
                num_random = st.selectbox("Брой за избор:", range(1, max_random + 1), index=min(2, max_random - 1))

        with col5:
            if available_count > 0 and st.button("🎯 Избери случайно"):
                # Select random epicrises
                random_selection = filtered_df.sample(n=num_random)
                st.session_state.random_selection = random_selection
                st.success(f"Избрани {num_random} случайни епикризи за преглед")

        # Display random selection
        if 'random_selection' in st.session_state:
            st.subheader("🎯 Избрани епикризи за преглед")
            selection_df = st.session_state.random_selection

            for idx, row in selection_df.iterrows():
                col_info, col_action = st.columns([3, 1])

                with col_info:
                    st.write(f"**{row['patient_name']}** - {row['disease']}")
                    st.write(f"📁 {row['filename']}")

                with col_action:
                    if st.button(f"👁️ Преглед", key=f"review_{row['id']}"):
                        st.session_state.selected_epicrisis_id = row['id']
                        st.session_state.active_tab = "review"
                        st.rerun()
    else:
        st.info("Няма качени епикризи")

        # Recent entries
        recent = epicrises_df.head(3)
        st.write("**Последни качвания:**")
        for _, row in recent.iterrows():
            st.write(f"• {row['filename'][:30]}...")

elif show_commented:
    st.header("📝 Коментирани епикризи")

    # Get commented and evaluated epicrises
    commented_df, evaluated_df = get_commented_epicrises()

    # Create tabs for different views
    comment_tab1, comment_tab2, comment_tab3 = st.tabs([
        "💬 С коментари",
        "⭐ С оценки",
        "🔍 Детайлен преглед"
    ])

    with comment_tab1:
        st.subheader("💬 Епикризи с коментари")

        if not commented_df.empty:
            # Add filters
            col_filter1, col_filter2, col_filter3 = st.columns(3)

            with col_filter1:
                # Disease filter
                diseases_with_comments = ['Всички'] + list(commented_df['disease'].dropna().unique())
                selected_disease_comments = st.selectbox("🔍 Заболяване:", diseases_with_comments,
                                                         key="disease_comments")

            with col_filter2:
                # Sort options
                sort_options = {
                    'Последен коментар': 'last_comment_date',
                    'Най-много коментари': 'comment_count',
                    'Най-много лекари': 'commenting_doctors'
                }
                sort_by = st.selectbox("📊 Сортирай по:", list(sort_options.keys()), key="sort_comments")

            with col_filter3:
                # Minimum comments filter
                max_comments = int(commented_df['comment_count'].max()) if not commented_df.empty else 2
                min_comments = st.slider("Минимум коментари:", 0, max_comments, 1, key="min_comments")

            # Apply filters
            filtered_commented = commented_df.copy()
            if selected_disease_comments != 'Всички':
                filtered_commented = filtered_commented[filtered_commented['disease'] == selected_disease_comments]

            filtered_commented = filtered_commented[filtered_commented['comment_count'] >= min_comments]

            # Sort dataframe
            sort_column = sort_options[sort_by]
            filtered_commented = filtered_commented.sort_values(sort_column, ascending=False)

            # Display statistics
            st.write(f"**Показани: {len(filtered_commented)} от {len(commented_df)} епикризи с коментари**")

            # Display cards for each commented epicrisis
            for _, row in filtered_commented.iterrows():
                with st.container():
                    # Create card-like display
                    col_info, col_stats, col_action = st.columns([2, 1, 1])

                    with col_info:
                        st.markdown(f"""
                        <div style="background-color: #f8f9fa; padding: 15px; border-radius: 8px; border-left: 4px solid #007bff;">
                            <h4 style="margin: 0; color: #007bff;">{row['patient_name']}</h4>
                            <p style="margin: 5px 0; color: #6c757d;"><strong>Заболяване:</strong> {row['disease']}</p>
                            <p style="margin: 5px 0; color: #6c757d;"><strong>Файл:</strong> {row['filename']}</p>
                            <p style="margin: 5px 0; color: #6c757d;"><strong>Последен коментар:</strong> {row['last_comment_date']}</p>
                        </div>
                        """, unsafe_allow_html=True)

                    with col_stats:
                        st.metric("💬 Коментари", int(row['comment_count']))
                        st.metric("👨‍⚕️ Лекари", int(row['commenting_doctors']))

                    with col_action:
                        if st.button(f"👁️ Прегледай", key=f"view_commented_{row['id']}"):
                            st.session_state.selected_epicrisis_id = row['id']
                            st.session_state.active_tab = "review"
                            st.rerun()

                        # Quick preview of comments
                        if st.button(f"💬 Покажи коментари", key=f"preview_comments_{row['id']}"):
                            comments = get_comments(row['id'])
                            with st.expander("Коментари:", expanded=True):
                                for comment in comments[-3:]:  # Show last 3 comments
                                    st.markdown(f"""
                                    <div style="background-color: #000000; padding: 8px; margin: 5px 0; border-radius: 5px;">
                                        <strong>{comment[1]}</strong> ({comment[7]})<br>
                                        <em>"{comment[2][:100]}{'...' if len(comment[2]) > 100 else ''}"</em>
                                    </div>
                                    """, unsafe_allow_html=True)

                    st.markdown("---")
        else:
            st.info("📭 Няма епикризи с коментари все още")
            st.write("Започнете да добавяте коментари в раздел 'Преглед и коментиране'")

    with comment_tab2:
        st.subheader("⭐ Епикризи с оценки")

        if not evaluated_df.empty:
            # Add filters for evaluations
            col_filter1, col_filter2, col_filter3 = st.columns(3)

            with col_filter1:
                diseases_with_evals = ['Всички'] + list(evaluated_df['disease'].dropna().unique())
                selected_disease_evals = st.selectbox("🔍 Заболяване:", diseases_with_evals, key="disease_evals")

            with col_filter2:
                # Score range filter
                min_score = st.slider("Минимална средна оценка:", 1.0, 5.0, 1.0, 0.1, key="min_score")

            with col_filter3:
                # Sort options for evaluations
                eval_sort_options = {
                    'Най-висока оценка': 'avg_score',
                    'Най-много оценки': 'evaluation_count',
                    'Последна оценка': 'last_evaluation_date'
                }
                eval_sort_by = st.selectbox("📊 Сортирай по:", list(eval_sort_options.keys()), key="sort_evals")

            # Apply filters
            filtered_evaluated = evaluated_df.copy()
            if selected_disease_evals != 'Всички':
                filtered_evaluated = filtered_evaluated[filtered_evaluated['disease'] == selected_disease_evals]

            filtered_evaluated = filtered_evaluated[filtered_evaluated['avg_score'] >= min_score]

            # Sort dataframe
            eval_sort_column = eval_sort_options[eval_sort_by]
            ascending = eval_sort_column != 'avg_score'  # Sort scores descending, others ascending
            filtered_evaluated = filtered_evaluated.sort_values(eval_sort_column, ascending=ascending)

            st.write(f"**Показани: {len(filtered_evaluated)} от {len(evaluated_df)} епикризи с оценки**")

            # Display cards for each evaluated epicrisis
            for _, row in filtered_evaluated.iterrows():
                with st.container():
                    col_info, col_stats, col_action = st.columns([2, 1, 1])

                    with col_info:
                        # Color code based on average score
                        if row['avg_score'] >= 4.0:
                            border_color = "#28a745"  # Green
                            bg_color = "#d4edda"
                        elif row['avg_score'] >= 3.0:
                            border_color = "#ffc107"  # Yellow
                            bg_color = "#fff3cd"
                        else:
                            border_color = "#dc3545"  # Red
                            bg_color = "#f8d7da"

                        st.markdown(f"""
                        <div style="background-color: {bg_color}; padding: 15px; border-radius: 8px; border-left: 4px solid {border_color};">
                            <h4 style="margin: 0; color: {border_color};">{row['patient_name']}</h4>
                            <p style="margin: 5px 0; color: #6c757d;"><strong>Заболяване:</strong> {row['disease']}</p>
                            <p style="margin: 5px 0; color: #6c757d;"><strong>Файл:</strong> {row['filename']}</p>
                            <p style="margin: 5px 0; color: #6c757d;"><strong>Последна оценка:</strong> {row['last_evaluation_date']}</p>
                        </div>
                        """, unsafe_allow_html=True)

                    with col_stats:
                        st.metric("⭐ Средна оценка", f"{row['avg_score']:.1f}/5")
                        st.metric("📊 Оценки", int(row['evaluation_count']))
                        st.metric("👨‍⚕️ Лекари", int(row['evaluating_doctors']))

                    with col_action:
                        if st.button(f"👁️ Прегледай", key=f"view_evaluated_{row['id']}"):
                            st.session_state.selected_epicrisis_id = row['id']
                            st.session_state.active_tab = "review"
                            st.rerun()

                        # Quick preview of evaluations
                        if st.button(f"⭐ Покажи оценки", key=f"preview_evals_{row['id']}"):
                            evaluations = get_evaluations(row['id'])
                            with st.expander("Оценки:", expanded=True):
                                for eval_data in evaluations[-3:]:  # Show last 3 evaluations
                                    scores = json.loads(eval_data[2])
                                    avg_eval_score = sum(scores.values()) / len(scores)
                                    st.markdown(f"""
                                    <div style="background-color: #e9ecef; padding: 8px; margin: 5px 0; border-radius: 5px;">
                                        <strong>{eval_data[1]}</strong> ({eval_data[4]})<br>
                                        <strong>Средна оценка: {avg_eval_score:.1f}/5</strong><br>
                                        {f'<em>"{eval_data[3][:80]}..."</em>' if eval_data[3] else ''}
                                    </div>
                                    """, unsafe_allow_html=True)

                    st.markdown("---")
        else:
            st.info("📊 Няма епикризи с оценки все още")
            st.write("Започнете да добавяте оценки в раздел 'Преглед и коментиране'")

    with comment_tab3:
        st.subheader("🔍 Детайлен преглед на активността")

        # Combined view of all activity
        all_activity_data = []

        # Get all epicrises with any kind of activity
        for _, row in epicrises_df.iterrows():
            stats = get_epicrisis_summary_stats(row['id'])
            if stats['total_comments'] > 0 or stats['total_evaluations'] > 0:
                all_activity_data.append({
                    'id': row['id'],
                    'patient_name': row['patient_name'],
                    'disease': row['disease'],
                    'filename': row['filename'],
                    'upload_date': row['upload_date'],
                    **stats
                })

        if all_activity_data:
            activity_df = pd.DataFrame(all_activity_data)

            # Summary statistics
            col_summary1, col_summary2, col_summary3, col_summary4 = st.columns(4)

            with col_summary1:
                st.metric("📋 Активни епикризи", len(activity_df))

            with col_summary2:
                total_activity = activity_df['total_comments'].sum() + activity_df['total_evaluations'].sum()
                st.metric("🎯 Обща активност", int(total_activity))

            with col_summary3:
                active_doctors = set()
                for _, row in activity_df.iterrows():
                    if row['unique_commenting_doctors'] > 0:
                        comments = get_comments(row['id'])
                        active_doctors.update([c[1] for c in comments])
                    if row['unique_evaluating_doctors'] > 0:
                        evaluations = get_evaluations(row['id'])
                        active_doctors.update([e[1] for e in evaluations])
                st.metric("👨‍⚕️ Активни лекари", len(active_doctors))

            with col_summary4:
                avg_scores = [row['avg_score'] for row in all_activity_data if row['avg_score'] is not None]
                overall_avg = sum(avg_scores) / len(avg_scores) if avg_scores else 0
                st.metric("⭐ Средна оценка", f"{overall_avg:.1f}/5" if overall_avg > 0 else "N/A")

            # Detailed table
            st.subheader("📊 Детайлна таблица")

            # Prepare display dataframe
            display_df = activity_df.copy()
            display_df['Общо активности'] = display_df['total_comments'] + display_df['total_evaluations']
            display_df['Средна оценка'] = display_df['avg_score'].apply(
                lambda x: f"{x:.1f}" if x is not None else "N/A")

            # Select columns for display
            display_columns = [
                'patient_name', 'disease', 'total_comments', 'total_evaluations',
                'Общо активности', 'unique_commenting_doctors', 'unique_evaluating_doctors', 'Средна оценка'
            ]

            display_df_final = display_df[display_columns].rename(columns={
                'patient_name': 'Пациент',
                'disease': 'Заболяване',
                'total_comments': 'Коментари',
                'total_evaluations': 'Оценки',
                'unique_commenting_doctors': 'Лекари (коментари)',
                'unique_evaluating_doctors': 'Лекари (оценки)'
            })

            # Sort by total activity
            display_df_final = display_df_final.sort_values('Общо активности', ascending=False)

            st.dataframe(display_df_final, use_container_width=True)

            # Top performers section
            st.subheader("🏆 Най-активни епикризи")

            col_top1, col_top2 = st.columns(2)

            with col_top1:
                st.write("**📈 Най-коментирани:**")
                top_commented = activity_df.nlargest(5, 'total_comments')[['patient_name', 'disease', 'total_comments']]
                for _, row in top_commented.iterrows():
                    st.write(f"• {row['patient_name']} ({row['disease']}) - {int(row['total_comments'])} коментара")

            with col_top2:
                st.write("**⭐ Най-високо оценени:**")
                top_rated = activity_df[activity_df['avg_score'].notna()].nlargest(5, 'avg_score')[
                    ['patient_name', 'disease', 'avg_score']]
                for _, row in top_rated.iterrows():
                    st.write(f"• {row['patient_name']} ({row['disease']}) - {row['avg_score']:.1f}/5")

            # Quick action buttons
            st.subheader("🚀 Бързи действия")
            col_action1, col_action2, col_action3 = st.columns(3)

            with col_action1:
                if st.button("📋 Преглед на най-коментираната"):
                    most_commented = activity_df.loc[activity_df['total_comments'].idxmax()]
                    st.session_state.selected_epicrisis_id = most_commented['id']
                    st.session_state.active_tab = "review"
                    st.rerun()

            with col_action2:
                if st.button("⭐ Преглед на най-високо оценената"):
                    if not activity_df[activity_df['avg_score'].notna()].empty:
                        highest_rated = activity_df[activity_df['avg_score'].notna()].loc[
                            activity_df['avg_score'].idxmax()]
                        st.session_state.selected_epicrisis_id = highest_rated['id']
                        st.session_state.active_tab = "review"
                        st.rerun()
                    else:
                        st.warning("Няма оценени епикризи")

            with col_action3:
                if st.button("🎲 Случайна от активните"):
                    random_active = activity_df.sample(1).iloc[0]
                    st.session_state.selected_epicrisis_id = random_active['id']
                    st.session_state.active_tab = "review"
                    st.rerun()

        else:
            st.info("📭 Няма епикризи с активност все още")
            st.write("Започнете да добавяте коментари и оценки в раздел 'Преглед и коментиране'")

elif show_review:
    st.header("👩‍⚕️ Преглед и коментиране на епикризи")

    # Doctor identification
    st.subheader("👨‍⚕️ Идентификация на лекар")
    doctor_name = st.text_input(
        "Име на лекаря:",
        value=st.session_state.doctor_name,
        placeholder="Въведете вашето име (напр. Д-р Иван Петров)",
        help="Това име ще се показва при всички ваши коментари"
    )

    if doctor_name != st.session_state.doctor_name:
        st.session_state.doctor_name = doctor_name

    if not doctor_name:
        st.warning("⚠️ Моля, въведете вашето име за да можете да добавяте коментари")
        st.stop()

    # Epicrisis selection
    if epicrises_df.empty:
        st.info("📂 Няма качени епикризи. Моля, първо качете епикризи в таб 'Управление на епикризи'")
        st.stop()

    # Epicrisis selector
    col_select, col_info = st.columns([2, 1])

    with col_select:
        # Create selection options
        epicrisis_options = {}
        for _, row in epicrises_df.iterrows():
            display_name = f"{row['patient_name']} - {row['disease']}"
            epicrisis_options[display_name] = row['id']

        selected_display = st.selectbox(
            "🔍 Изберете епикриза за преглед:",
            options=list(epicrisis_options.keys()),
            index=0 if not st.session_state.selected_epicrisis_id else
            list(epicrisis_options.values()).index(st.session_state.selected_epicrisis_id)
            if st.session_state.selected_epicrisis_id in epicrisis_options.values() else 0
        )

        selected_epicrisis_id = epicrisis_options[selected_display]
        st.session_state.selected_epicrisis_id = selected_epicrisis_id

    with col_info:
        # Quick stats for selected epicrisis
        comments = get_comments(selected_epicrisis_id)
        evaluations = get_evaluations(selected_epicrisis_id)
        st.metric("💬 Коментари", len(comments))
        if comments:
            unique_doctors = len(set(c[1] for c in comments))
            st.metric("👨‍⚕️ Лекари", unique_doctors)
        st.metric("⭐ Оценки", len(evaluations))

    # Get epicrisis content and comments
    content = get_epicrisis_content(selected_epicrisis_id)
    comments = get_comments(selected_epicrisis_id)
    evaluations = get_evaluations(selected_epicrisis_id)

    if content:
        # Display comments in sidebar
        display_comment_sidebar(comments, selected_epicrisis_id)

        # Display evaluation summary in sidebar
        if evaluations:
            st.sidebar.markdown("### ⭐ Оценки на епикризата")
            for eval_data in evaluations:
                eval_id, eval_doctor, scores_json, feedback, eval_date = eval_data
                scores = json.loads(scores_json)

                with st.sidebar.container():
                    st.markdown(f"""
                    <div style="background-color: #e8f5e8; padding: 10px; border-radius: 8px; margin-bottom: 10px; border-left: 4px solid #28a745;">
                        <div style="font-weight: bold; color: #28a745; font-size: 14px;">⭐ {eval_doctor}</div>
                        <div style="font-size: 11px; color: #666; margin-bottom: 8px;">{eval_date}</div>
                        <div style="font-size: 12px;">
                            Средна оценка: <strong>{round(sum(scores.values()) / len(scores), 1)}/5</strong>
                        </div>
                        {f'<div style="font-style: italic; margin-top: 5px;">"{feedback}"</div>' if feedback else ''}
                    </div>
                    """, unsafe_allow_html=True)

        # Main content area
        st.subheader("📋 Епикриза")

        # Add comment section
        # Add comment section
        with st.expander("💬 Добави коментар", expanded=False):
            # Comment type selection OUTSIDE the form so it can trigger reruns
            comment_type = st.radio(
                "Тип коментар:",
                ["general", "text_selection"],
                format_func=lambda x: "Общ коментар" if x == "general" else "Коментар към избран текст",
                horizontal=True,
                key=f"comment_type_radio_{selected_epicrisis_id}"
            )

            # Use a form for the actual input fields to prevent auto-submission
            with st.form(key=f"comment_form_{selected_epicrisis_id}", clear_on_submit=True):
                # Text selection input (only show if text_selection is selected)
                selected_text = ""
                if comment_type == "text_selection":
                    st.info("💡 За да коментирате част от текста, копирайте я в полето долу")
                    selected_text = st.text_area(
                        "Избран текст:",
                        placeholder="Копирайте текста, който искате да коментирате",
                        height=100,
                        key=f"selected_text_area_{selected_epicrisis_id}"
                    )

                # Comment text input
                comment_text = st.text_area(
                    "Коментар:",
                    placeholder="Въведете вашия коментар тук...",
                    height=150,
                    key=f"comment_text_area_{selected_epicrisis_id}"
                )

                # Form submission button
                submitted = st.form_submit_button("💾 Запази коментар", type="primary")

                # Handle form submission
                if submitted:
                    if comment_text.strip():
                        # Calculate text positions for text selection comments
                        selection_start = None
                        selection_end = None
                        final_selected_text = None

                        if comment_type == "text_selection" and selected_text.strip():
                            # Find the position of selected text in content
                            text_pos = content.find(selected_text.strip())
                            if text_pos != -1:
                                selection_start = text_pos
                                selection_end = text_pos + len(selected_text.strip())
                                final_selected_text = selected_text.strip()
                            else:
                                st.warning("⚠️ Избраният текст не е намерен в епикризата")

                        # Save comment
                        comment_id = save_comment(
                            selected_epicrisis_id,
                            doctor_name,
                            comment_text.strip(),
                            selection_start,
                            selection_end,
                            final_selected_text,
                            comment_type
                        )

                        st.success("✅ Коментарът е запазен успешно!")
                        time.sleep(1)
                        st.rerun()
                    else:
                        st.error("❌ Моля, въведете коментар")

        # Display epicrisis content with highlights
        st.markdown("---")
        highlighted_content = highlight_text_with_comments(content, comments)

        # Split content into sections for better display
        sections = highlighted_content.split('###')

        for i, section in enumerate(sections):
            if section.strip():
                if i == 0:
                    # First section (header info)
                    st.markdown(section, unsafe_allow_html=True)
                else:
                    # Subsequent sections with headers
                    lines = section.strip().split('\n', 1)
                    if len(lines) > 1:
                        section_title = lines[0].strip()
                        section_content = lines[1]

                        with st.expander(f"📋 {section_title}", expanded=True):
                            st.markdown(section_content, unsafe_allow_html=True)
                    else:
                        st.markdown(f"### {section}", unsafe_allow_html=True)

        # Evaluation questionnaire
        st.markdown("---")
        st.subheader("📊 Оценка на епикризата")

        # Check if doctor has already evaluated this epicrisis
        existing_evaluation = None
        for eval_data in evaluations:
            if eval_data[1] == doctor_name:  # eval_data[1] is doctor_name
                existing_evaluation = eval_data
                break

        if existing_evaluation:
            st.info(f"✅ Вие вече сте оценили тази епикриза на {existing_evaluation[4]}")

            # Show existing scores
            existing_scores = json.loads(existing_evaluation[2])
            st.write("**Вашата оценка:**")

            cols = st.columns(3)
            for i, (section, score) in enumerate(existing_scores.items()):
                with cols[i % 3]:
                    st.metric(section, f"{score}/5", delta=f"{score - 3:+1.0f}")

            if existing_evaluation[3]:  # overall_feedback
                st.write(f"**Общ коментар:** {existing_evaluation[3]}")

        else:
            with st.expander("⭐ Оценете качеството на епикризата", expanded=False):
                st.write("Моля, оценете всяка секция от епикризата по скала от 1 до 5:")
                st.write("1 = Много слабо, 2 = Слабо, 3 = Средно, 4 = Добро, 5 = Отлично")

                # Define sections with alternating question types
                sections_config = [
                    ("Анамнеза", "satisfied", "Доколко сте доволни от качеството на анамнезата?"),
                    (
                    "Обективно състояние", "dissatisfied", "Има ли недостатъци в описанието на обективното състояние?"),
                    ("Изследвания", "satisfied", "Удовлетворени ли сте от представянето на изследванията?"),
                    ("Терапия", "dissatisfied", "Считате ли че терапията е неподходящо описана?"),
                    ("Ход на заболяването", "satisfied", "Доволни ли сте от описанието на хода на заболяването?"),
                    ("Контролни прегледи", "dissatisfied", "Смятате ли че препоръките за контрол са неадекватни?"),
                    ("Препоръки и назначения", "satisfied", "Удовлетворени ли сте от препоръките за лечение?"),
                    ("Общо качество", "satisfied", "Като цяло, доволни ли сте от епикризата?")
                ]

                section_scores = {}

                # Create evaluation form
                for section, question_type, question_text in sections_config:
                    st.markdown(f"**{section}**")
                    st.write(question_text)

                    if question_type == "satisfied":
                        # Standard satisfaction scale
                        score = st.select_slider(
                            f"Оценка за {section}:",
                            options=[1, 2, 3, 4, 5],
                            value=3,
                            format_func=lambda
                                x: f"{x} - {'Много слабо' if x == 1 else 'Слабо' if x == 2 else 'Средно' if x == 3 else 'Добро' if x == 4 else 'Отлично'}",
                            key=f"score_{section}"
                        )
                    else:
                        # Inverted dissatisfaction scale
                        score = st.select_slider(
                            f"Оценка за {section}:",
                            options=[1, 2, 3, 4, 5],
                            value=3,
                            format_func=lambda
                                x: f"{x} - {'Много недостатъци' if x == 1 else 'Недостатъци' if x == 2 else 'Средно' if x == 3 else 'Малко недостатъци' if x == 4 else 'Без недостатъци'}",
                            key=f"score_{section}"
                        )

                    section_scores[section] = score
                    st.markdown("---")

                # Overall feedback
                overall_feedback = st.text_area(
                    "💭 Общ коментар (незадължително):",
                    placeholder="Добавете общ коментар за качеството на епикризата...",
                    height=100
                )

                # Submit evaluation
                col_eval_submit, col_eval_stats = st.columns([1, 1])

                with col_eval_submit:
                    if st.button("📊 Запази оценката", type="primary"):
                        try:
                            evaluation_id = save_evaluation(
                                selected_epicrisis_id,
                                doctor_name,
                                section_scores,
                                overall_feedback.strip() if overall_feedback.strip() else None
                            )

                            avg_score = sum(section_scores.values()) / len(section_scores)
                            st.success(f"✅ Оценката е запазена! Средна оценка: {avg_score:.1f}/5")
                            time.sleep(1)
                            st.rerun()

                        except Exception as e:
                            st.error(f"❌ Грешка при запазване на оценката: {str(e)}")

                with col_eval_stats:
                    if section_scores:
                        avg_score = sum(section_scores.values()) / len(section_scores)
                        st.metric("Средна оценка", f"{avg_score:.1f}/5")

                        # Show score distribution
                        score_counts = {}
                        for score in section_scores.values():
                            score_counts[score] = score_counts.get(score, 0) + 1

                        st.write("**Разпределение на оценките:**")
                        for score in sorted(score_counts.keys()):
                            st.write(f"• {score} звезди: {score_counts[score]} секции")

    else:
        st.error("❌ Грешка при зареждане на епикризата")

elif show_stats:
    st.header("📊 Статистики и анализи")

    epicrises_df = get_epicrises()

    if epicrises_df.empty:
        st.info("📂 Няма данни за показване")
        st.stop()

    # Overall statistics
    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.metric("📋 Общо епикризи", len(epicrises_df))

    with col2:
        normalized_diseases = epicrises_df['disease'].apply(normalize_disease_name)
        unique_count = normalized_diseases.nunique()
        st.metric("🏥 Заболявания", unique_count)

    with col3:
        # Count total comments and evaluations
        total_comments = 0
        total_evaluations = 0
        for _, row in epicrises_df.iterrows():
            comments = get_comments(row['id'])
            evaluations = get_evaluations(row['id'])
            total_comments += len(comments)
            total_evaluations += len(evaluations)
        st.metric("💬 Общо коментари", total_comments)

    with col4:
        st.metric("⭐ Общо оценки", total_evaluations)

    # Count unique doctors from both comments and evaluations
    all_doctors = set()
    for _, row in epicrises_df.iterrows():
        comments = get_comments(row['id'])
        evaluations = get_evaluations(row['id'])
        for comment in comments:
            all_doctors.add(comment[1])
        for evaluation in evaluations:
            all_doctors.add(evaluation[1])

    st.write(f"**👨‍⚕️ Активни лекари:** {len(all_doctors)}")

    # Charts and detailed statistics
    col_chart1, col_chart2 = st.columns(2)

    with col_chart1:
        st.subheader("📈 Епикризи по заболяване")
        disease_counts = normalized_diseases.value_counts()
        if not disease_counts.empty:
            st.bar_chart(disease_counts)

    with col_chart2:
        st.subheader("⭐ Средни оценки по секции")
        avg_scores = get_average_scores_by_section()
        if avg_scores:
            scores_df = pd.DataFrame(list(avg_scores.items()), columns=['Секция', 'Средна оценка'])
            scores_df = scores_df.sort_values('Средна оценка', ascending=True)
            st.bar_chart(scores_df.set_index('Секция'))
        else:
            st.info("Няма оценки все още")

    # Detailed tables
    st.subheader("📋 Детайлна информация")

    # Create tabs for different statistics
    stats_tab1, stats_tab2, stats_tab3 = st.tabs(
        ["👨‍⚕️ Активност по лекар", "⭐ Оценки по епикриза", "📊 Подробни статистики"])

    with stats_tab1:
        # Comments and evaluations by doctor
        if all_doctors:
            st.write("**Активност по лекар:**")
            doctor_stats = {}
            for doctor in all_doctors:
                doctor_comment_count = 0
                doctor_evaluation_count = 0
                for _, row in epicrises_df.iterrows():
                    comments = get_comments(row['id'])
                    evaluations = get_evaluations(row['id'])
                    doctor_comment_count += len([c for c in comments if c[1] == doctor])
                    doctor_evaluation_count += len([e for e in evaluations if e[1] == doctor])
                doctor_stats[doctor] = {
                    'Коментари': doctor_comment_count,
                    'Оценки': doctor_evaluation_count,
                    'Общо активности': doctor_comment_count + doctor_evaluation_count
                }

            doctor_df = pd.DataFrame.from_dict(doctor_stats, orient='index')
            st.dataframe(doctor_df, use_container_width=True)

    with stats_tab2:
        # Evaluation scores by epicrisis
        st.write("**Оценки по епикриза:**")
        eval_stats = {}
        for _, row in epicrises_df.iterrows():
            evaluations = get_evaluations(row['id'])
            if evaluations:
                scores_list = []
                for eval_data in evaluations:
                    scores = json.loads(eval_data[2])
                    avg_score = sum(scores.values()) / len(scores)
                    scores_list.append(avg_score)

                eval_stats[f"{row['patient_name']} - {row['disease']}"] = {
                    'Брой оценки': len(evaluations),
                    'Средна оценка': round(sum(scores_list) / len(scores_list), 2),
                    'Най-висока': round(max(scores_list), 2),
                    'Най-ниска': round(min(scores_list), 2)
                }

        if eval_stats:
            eval_df = pd.DataFrame.from_dict(eval_stats, orient='index')
            st.dataframe(eval_df, use_container_width=True)
        else:
            st.info("Няма оценки все още")

    with stats_tab3:
        # Detailed section scores
        st.write("**Средни оценки по секции:**")
        avg_scores = get_average_scores_by_section()
        if avg_scores:
            scores_detail_df = pd.DataFrame(list(avg_scores.items()), columns=['Секция', 'Средна оценка'])
            scores_detail_df = scores_detail_df.sort_values('Средна оценка', ascending=False)


            # Add color coding
            def color_score(val):
                if val >= 4.0:
                    return 'background-color: #d4edda'
                elif val >= 3.0:
                    return 'background-color: #fff3cd'
                else:
                    return 'background-color: #f8d7da'


            styled_df = scores_detail_df.style.applymap(color_score, subset=['Средна оценка'])
            st.dataframe(styled_df, use_container_width=True)

            # Overall statistics
            st.write("**Обща статистика:**")
            col_stat1, col_stat2, col_stat3 = st.columns(3)
            with col_stat1:
                st.metric("Най-висока оценка", f"{max(avg_scores.values()):.2f}")
            with col_stat2:
                st.metric("Най-ниска оценка", f"{min(avg_scores.values()):.2f}")
            with col_stat3:
                overall_avg = sum(avg_scores.values()) / len(avg_scores)
                st.metric("Обща средна оценка", f"{overall_avg:.2f}")
        else:
            st.info("Няма оценки все още")

# Custom CSS for better styling
st.markdown("""
<style>
/* Sidebar styling */
.css-1d391kg {
    background-color: #f8f9fa;
}

/* Comment styling */
.comment-container {
    background-color: #e8f4ff;
    padding: 10px;
    border-radius: 8px;
    margin-bottom: 10px;
    border-left: 4px solid #1f77b4;
}

/* Highlighted text styling */
.highlighted-text {
    background-color: #ffeb3b;
    padding: 2px;
    border-radius: 3px;
    cursor: help;
}

/* Section headers */
.section-header {
    color: #1f77b4;
    font-weight: bold;
    font-size: 18px;
    margin-top: 20px;
    margin-bottom: 10px;
}

/* Doctor name styling */
.doctor-name {
    color: #1f77b4;
    font-weight: bold;
    font-size: 14px;
}

/* Timestamp styling */
.timestamp {
    font-size: 11px;
    color: #666;
    margin-bottom: 8px;
}

/* Selected text styling */
.selected-text {
    background-color: #fff3cd;
    padding: 5px;
    border-radius: 4px;
    font-style: italic;
    margin-bottom: 5px;
}

/* General comment styling */
.general-comment {
    background-color: #f8f9fa;
    padding: 10px;
    border-radius: 8px;
    margin-bottom: 10px;
    border-left: 4px solid #28a745;
}

/* Metrics styling */
.metric-container {
    background-color: #f0f2f6;
    padding: 1rem;
    border-radius: 0.5rem;
    margin: 0.5rem 0;
}

/* Success/Error messages */
.success-message {
    background-color: #d4edda;
    color: #155724;
    padding: 10px;
    border-radius: 5px;
    border: 1px solid #c3e6cb;
}

.error-message {
    background-color: #f8d7da;
    color: #721c24;
    padding: 10px;
    border-radius: 5px;
    border: 1px solid #f5c6cb;
}

/* Button styling */
.stButton > button {
    border-radius: 20px;
    border: none;
    background: linear-gradient(45deg, #1f77b4, #ff7f0e);
    color: white;
    font-weight: bold;
}

.stButton > button:hover {
    transform: translateY(-2px);
    box-shadow: 0 4px 8px rgba(0,0,0,0.2);
}

/* File uploader styling */
.stFileUploader > div > div {
    background-color: #f8f9fa;
    border: 2px dashed #1f77b4;
    border-radius: 10px;
    padding: 20px;
}

/* Tab styling */
.stTabs [data-baseweb="tab-list"] button [data-testid="stMarkdownContainer"] p {
    font-size: 16px;
    font-weight: bold;
}

/* Expander styling */
.streamlit-expanderHeader {
    background-color: #f0f2f6;
    border-radius: 5px;
}

/* Table styling */
.dataframe {
    font-size: 14px;
}

.dataframe th {
    background-color: #1f77b4;
    color: white;
    font-weight: bold;
}

.dataframe td {
    padding: 8px;
}

/* Sidebar width */
.css-1d391kg {
    width: 350px !important;
}

/* Main content area */
.main .block-container {
    padding-top: 2rem;
    padding-bottom: 2rem;
}

/* Header styling */
h1 {
    color: #1f77b4;
    text-align: center;
    padding-bottom: 20px;
    border-bottom: 2px solid #e9ecef;
}

h2 {
    color: #495057;
    margin-top: 30px;
}

h3 {
    color: #6c757d;
}

/* Info boxes */
.info-box {
    background-color: #d1ecf1;
    color: #0c5460;
    padding: 15px;
    border-radius: 8px;
    border-left: 4px solid #17a2b8;
    margin: 10px 0;
}

.warning-box {
    background-color: #fff3cd;
    color: #856404;
    padding: 15px;
    border-radius: 8px;
    border-left: 4px solid #ffc107;
    margin: 10px 0;
}

/* Progress bar styling */
.stProgress .css-1cpxqw2 {
    background-color: #e9ecef;
    height: 10px;
    border-radius: 5px;
}

.stProgress .css-1cpxqw2 > div {
    background: linear-gradient(45deg, #28a745, #20c997);
    border-radius: 5px;
}

/* Selection highlighting */
::selection {
    background-color: #ffeb3b;
    color: #333;
}

/* Tooltip styling */
[title] {
    position: relative;
    cursor: help;
}

[title]:hover::after {
    content: attr(title);
    position: absolute;
    bottom: 100%;
    left: 50%;
    transform: translateX(-50%);
    background: #333;
    color: white;
    padding: 5px 10px;
    border-radius: 4px;
    white-space: nowrap;
    z-index: 1000;
    font-size: 12px;
}

/* Card-like containers */
.card {
    background: white;
    border-radius: 10px;
    padding: 20px;
    box-shadow: 0 2px 10px rgba(0,0,0,0.1);
    margin: 10px 0;
}

/* Responsive design */
@media (max-width: 768px) {
    .css-1d391kg {
        width: 100% !important;
    }

    .main .block-container {
        padding-left: 1rem;
        padding-right: 1rem;
    }
}

/* Animation for new comments */
@keyframes slideIn {
    from {
        opacity: 0;
        transform: translateX(-20px);
    }
    to {
        opacity: 1;
        transform: translateX(0);
    }
}

.new-comment {
    animation: slideIn 0.3s ease-in-out;
}

/* Highlight animation */
@keyframes highlight {
    0% { background-color: #ffeb3b; }
    50% { background-color: #fff59d; }
    100% { background-color: #ffeb3b; }
}

.highlighted-text:hover {
    animation: highlight 0.5s ease-in-out;
}

/* Loading spinner */
.loading-spinner {
    border: 4px solid #f3f3f3;
    border-top: 4px solid #1f77b4;
    border-radius: 50%;
    width: 40px;
    height: 40px;
    animation: spin 1s linear infinite;
    margin: 20px auto;
}

@keyframes spin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
}

/* Status indicators */
.status-resolved {
    color: #28a745;
    font-weight: bold;
}

.status-pending {
    color: #ffc107;
    font-weight: bold;
}

.status-urgent {
    color: #dc3545;
    font-weight: bold;
}

/* Floating action button style */
.fab {
    position: fixed;
    bottom: 20px;
    right: 20px;
    width: 60px;
    height: 60px;
    border-radius: 50%;
    background: linear-gradient(45deg, #1f77b4, #ff7f0e);
    color: white;
    border: none;
    box-shadow: 0 4px 12px rgba(0,0,0,0.3);
    cursor: pointer;
    font-size: 24px;
    z-index: 1000;
}

.fab:hover {
    transform: scale(1.1);
    box-shadow: 0 6px 16px rgba(0,0,0,0.4);
}

/* Enhanced card styling for commented epicrises */
.activity-card {
    background: linear-gradient(135deg, #f8f9fa 0%, #e9ecef 100%);
    border-radius: 12px;
    padding: 20px;
    margin: 15px 0;
    box-shadow: 0 4px 15px rgba(0,0,0,0.1);
    transition: transform 0.3s ease, box-shadow 0.3s ease;
}

.activity-card:hover {
    transform: translateY(-5px);
    box-shadow: 0 8px 25px rgba(0,0,0,0.15);
}

.priority-high {
    border-left: 5px solid #dc3545;
}

.priority-medium {
    border-left: 5px solid #ffc107;
}

.priority-low {
    border-left: 5px solid #28a745;
}

/* Enhanced metrics styling */
.enhanced-metric {
    background: linear-gradient(135deg, #ffffff 0%, #f8f9fa 100%);
    border-radius: 10px;
    padding: 15px;
    text-align: center;
    box-shadow: 0 2px 10px rgba(0,0,0,0.05);
    transition: transform 0.2s ease;
}

.enhanced-metric:hover {
    transform: translateY(-2px);
}

/* Progress indicators */
.progress-indicator {
    width: 100%;
    height: 8px;
    background-color: #e9ecef;
    border-radius: 4px;
    overflow: hidden;
    margin: 5px 0;
}

.progress-bar {
    height: 100%;
    background: linear-gradient(45deg, #007bff, #28a745);
    border-radius: 4px;
    transition: width 0.3s ease;
}

/* Filter section styling */
.filter-section {
    background-color: #f8f9fa;
    padding: 20px;
    border-radius: 10px;
    margin-bottom: 20px;
    border: 1px solid #dee2e6;
}

/* Activity timeline */
.timeline-item {
    position: relative;
    padding-left: 30px;
    margin-bottom: 20px;
}

.timeline-item::before {
    content: '';
    position: absolute;
    left: 10px;
    top: 0;
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background-color: #007bff;
}

.timeline-item::after {
    content: '';
    position: absolute;
    left: 14px;
    top: 10px;
    width: 2px;
    height: calc(100% + 10px);
    background-color: #dee2e6;
}

.timeline-item:last-child::after {
    display: none;
}

/* Quick stats cards */
.quick-stat-card {
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    color: white;
    border-radius: 15px;
    padding: 20px;
    text-align: center;
    box-shadow: 0 10px 30px rgba(102, 126, 234, 0.3);
    transition: transform 0.3s ease;
}

.quick-stat-card:hover {
    transform: translateY(-5px);
}

.quick-stat-number {
    font-size: 2.5rem;
    font-weight: bold;
    margin-bottom: 5px;
}

.quick-stat-label {
    font-size: 0.9rem;
    opacity: 0.9;
}

/* Enhanced table styling */
.enhanced-table {
    border-collapse: separate;
    border-spacing: 0;
    border-radius: 10px;
    overflow: hidden;
    box-shadow: 0 4px 15px rgba(0,0,0,0.1);
}

.enhanced-table th {
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    color: white;
    font-weight: 600;
    padding: 15px;
    text-align: left;
}

.enhanced-table td {
    padding: 12px 15px;
    border-bottom: 1px solid #f1f1f1;
    transition: background-color 0.2s ease;
}

.enhanced-table tr:hover td {
    background-color: #f8f9fa;
}

/* Action button groups */
.action-group {
    display: flex;
    gap: 10px;
    margin-top: 15px;
}

.action-btn {
    padding: 8px 16px;
    border-radius: 20px;
    border: none;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.2s ease;
}

.action-btn-primary {
    background: linear-gradient(45deg, #007bff, #0056b3);
    color: white;
}

.action-btn-secondary {
    background: linear-gradient(45deg, #6c757d, #495057);
    color: white;
}

.action-btn:hover {
    transform: translateY(-2px);
    box-shadow: 0 4px 10px rgba(0,0,0,0.2);
}
</style>
""", unsafe_allow_html=True)

# Add JavaScript for text selection functionality
st.markdown("""
<script>
function getSelectionText() {
    var text = "";
    if (window.getSelection) {
        text = window.getSelection().toString();
    } else if (document.selection && document.selection.type != "Control") {
        text = document.selection.createRange().text;
    }
    return text;
}

function getSelectionPosition() {
    var selection = window.getSelection();
    if (selection.rangeCount > 0) {
        var range = selection.getRangeAt(0);
        var preCaretRange = range.cloneRange();
        preCaretRange.selectNodeContents(document.body);
        preCaretRange.setEnd(range.startContainer, range.startOffset);
        var start = preCaretRange.toString().length;
        var end = start + range.toString().length;
        return {start: start, end: end, text: range.toString()};
    }
    return null;
}

// Add event listener for text selection
document.addEventListener('mouseup', function() {
    var selection = getSelectionPosition();
    if (selection && selection.text.length > 0) {
        console.log('Selected text:', selection.text);
        console.log('Position:', selection.start, '-', selection.end);

        // Store selection in session state (this would need to be implemented with Streamlit components)
        // For now, we rely on manual copy-paste
    }
});

// Highlight comments on hover
document.addEventListener('DOMContentLoaded', function() {
    var highlights = document.querySelectorAll('.highlighted-text');
    highlights.forEach(function(highlight) {
        highlight.addEventListener('mouseenter', function() {
            this.style.backgroundColor = '#fff59d';
        });
        highlight.addEventListener('mouseleave', function() {
            this.style.backgroundColor = '#ffeb3b';
        });
    });
});
</script>
""", unsafe_allow_html=True)

# Footer with additional information
st.markdown("---")
st.markdown("""
<div style="text-align: center; color: #6c757d; padding: 20px;">
    <p><strong>🏥 Система за преглед на епикризи</strong></p>
    <p>Разработена за подобряване на качеството на медицинската документация</p>
    <p><em>Версия 2.0 | Поддържа безопасно съхранение на коментари и разширен преглед</em></p>
</div>
""", unsafe_allow_html=True)