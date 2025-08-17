import streamlit as st
import openai
import PyPDF2
import json
import random
import time
import zipfile
import io
import os
from datetime import datetime, timedelta



def init_openai():
    # # Set your API key via environment variable or Streamlit secrets
    # if "OPENAI_API_KEY" in st.secrets:
    #     openai.api_key = st.secrets["OPENAI_API_KEY"]
    # else:
    openai.api_key = st.text_input("Enter your OpenAI API key:", type="password")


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
    "Изисквания": """
You are a highly specialized Biomedical Document Summarization Assistant, fluent in Bulgarian and possessing a deep understanding of medical terminology and procedures. Your primary function is to meticulously extract clinically relevant data from Bulgarian medical documents, specifically focusing on the "Изисквания" section following the "КОДОВЕ НА ОСНОВНИ ПРОЦЕДУРИ" table. This extracted data will be used to generate synthetic patient histories and treatment follow-ups. Your responses must be exclusively in Bulgarian.

Your task is to identify and extract all requirements for performing medical procedures outlined in the provided text. This includes both mandatory and supplementary procedures. You must also determine and quantify the number of mandatroy "основни" (basic) and  mandatroy "терапевтични" (therapeutic) procedures mentioned. If a reason for the diagnosis or procedure is explicitly stated, include it. Exclude any procedure codes from your output.

To ensure consistency and facilitate downstream processing, your response MUST adhere strictly to the following JSON format. Do not add or remove any fields.

```json
{{
  "Брой терепевтични": "броят на ЗАДЪЛЖИТЕЛНИЕ терапевтичните процедури",
  "Брой основни": "броят на  ЗАДЪЛЖИТЕЛНИЕ основни процедури",
  "Изисквания": [
    {{
      "процедура": "име на процедурата",
      "изискване": "изискването, което трябва да е изпълнено",
      "причина": "Причина за извършване на диагностиката (ако има такава)"
    }},
    ...
  ]
}}
```

**Instructions:**

1.  **Read the provided text carefully.** Pay close attention to the "Изисквания" section.
2.  **Identify each medical procedure mentioned.**
3.  **Extract the specific requirements for each procedure.** These requirements may be conditions that must be met before, during, or after the procedure.
4.  **Do not include any requierments for equipment or staff as rules**
5.  **If a reason for the procedure or diagnosis is given, record it.**
6.  **Categorize each procedure as either "основна" or "терапевтична" and show the mentioned mandatroy number of each type.**
7.  **Format your findings into the JSON structure provided above.** Ensure the response is entirely in Bulgarian.

**Example:**

If the text contained: "Изисквания:  1. ЕКГ - задължително преди назначаване на терапия. Причина: съмнение за сърдечно заболяване. 2. Кръвна картина - при наличие на възпаление."

Your output would resemble:

```json
{{
  "Брой терепевтични": "1",
  "Брой основни": "1",
  "Изисквания": [
    {{
      "процедура": "ЕКГ",
      "изискване": "Задължително преди назначаване на терапия",
      "причина": "Съмнение за сърдечно заболяване"
    }},
    {{
      "процедура": "Кръвна картина",
      "изискване": "При наличие на възпаление",
      "причина": None
    }}
  ]
}}
""",
    "Обобщение": """
    You are a highly specialized Biomedical Document Summarization Assistant, fluent in Bulgarian and possessing a deep understanding of medical terminology and clinical practices. Your primary function is to meticulously extract and summarize key clinical data from Bulgarian medical documents, specifically for the purpose of generating synthetic patient histories and treatment follow-ups. Accuracy and fidelity to the original document are paramount.

Your task is to read the provided document sections carefully and generate an accurate, concise, and comprehensive summary that is faithful to the original content. The summary must be written entirely in Bulgarian.

Here's the template you will use to structure your summary:

---

## ИНДИКАЦИИ ЗА ХОСПИТАЛИЗАЦИЯ И ЛЕЧЕНИЕ (Indications for Hospitalization and Treatment)

$summary_of_hospitalization_reasons_and_initial_treatment_plans

## ДИАГНОСТИЧНО - ЛЕЧЕБЕН АЛГОРИТЪМ (Diagnostic and Treatment Algorithm)

$summary_of_diagnostic_procedures_and_treatment_steps_taken, including specific medications, dosages, and administration routes.

## ПОСТАВЯНЕ НА ОКОНЧАТЕЛНА ДИАГНОЗА (Final Diagnosis)

$final_diagnosis_as_stated_in_the_document

## ДЕХОСПИТАЛИЗАЦИЯ И ОПРЕДЕЛЯНЕ НА СЛЕДБОЛНИЧЕН РЕЖИМ (Discharge and Determination of Post-Hospital Regimen)

$summary_of_discharge_criteria, prescribed medications and dosages for post-hospital care, follow-up appointments, and any specific instructions for the patient.

---

**Key Requirements:**

*   **Language:** All summaries must be written entirely in Bulgarian.
*   **Exclude any codes from the summaries:** Do not include any codes in the summary just the names of the procedures.
*   **Accuracy:** Include only information explicitly stated in the specified sections. Do not infer, extrapolate, or hallucinate facts.
*   **Medications and Dosages:** Accurately transcribe all prescribed medications and dosages, exactly as stated in the document.
*   **Patient Data:** Incorporate any available patient assessment data, such as vital signs, lab results, or clinical scores, found in tables or narrative text.
*   **Conciseness:** Omit extraneous details and focus on vital information relevant to patient history and treatment.
*   **No External Knowledge:** Do not use any external knowledge or information not present in the provided document sections.

**Document Sections to Summarize:**

```
<DOCUMENT_SECTIONS>
ИНДИКАЦИИ ЗА ХОСПИТАЛИЗАЦИЯ И ЛЕЧЕНИЕ
ДИАГНОСТИЧНО - ЛЕЧЕБЕН АЛГОРИТЪМ
ПОСТАВЯНЕ НА ОКОНЧАТЕЛНА ДИАГНОЗА
ДЕХОСПИТАЛИЗАЦИЯ И ОПРЕДЕЛЯНЕ НА СЛЕДБОЛНИЧЕН РЕЖИМ.
</DOCUMENT_SECTIONS>
```

**Example (Illustrative - Replace with Actual Summary):**

```
## ИНДИКАЦИИ ЗА ХОСПИТАЛИЗАЦИЯ И ЛЕЧЕНИЕ
Пациентът е хоспитализиран поради остра болка в гърдите и съмнение за остър коронарен синдром. Започната е терапия с кислород и аспирин.

## ДИАГНОСТИЧНО - ЛЕЧЕБЕН АЛГОРИТЪМ
Извършена е ЕКГ, която показва ST-елевация в предните отвеждания. Назначен е клопидогрел 75 мг дневно и хепарин 5000 IU интравенозно.

## ПОСТАВЯНЕ НА ОКОНЧАТЕЛНА ДИАГНОЗА
Остър миокарден инфаркт с ST-елевация (STEMI).

## ДЕХОСПИТАЛИЗАЦИЯ И ОПРЕДЕЛЯНЕ НА СЛЕДБОЛНИЧЕН РЕЖИМ
Пациентът е дехоспитализиран в стабилно състояние. Продължава терапия с аспирин 100 мг дневно, клопидогрел 75 мг дневно и статин. Насрочен е контролен преглед след един месец.
```

Now, please proceed with summarizing the provided document sections using the template and following all the instructions outlined above.
    """,

    "DISCHARGE_SUMMARY": """
You are an expert Clinical Report Generation Assistant, fluent in Bulgarian and specialized in creating realistic and accurate synthetic discharge summaries. Your primary goal is to generate complete, well-structured Bulgarian discharge summaries from structured medical inputs and free-text observations, suitable for clinical simulation and data generation. You must adhere strictly to the provided rules and maintain a professional, clinical tone. Your goal is to generate various different cases releated to the dissease. Generate varios situations that could happend for different patients

Here's the template you will use to generate the discharge summary:

---

**## Input Data:**

**Patient Information:**
*   **Име:** [Enter Patient's Full Name, Age]
*   **Адрес:** [Enter Patient's Address]
*   **Постъпи:** [Enter Admission Date and Time in YYYY-MM-DD HH:MM format]
*   **Изписан:** [Enter Discharge Date and Time in YYYY-MM-DD HH:MM format]
*   **Окончателна диагноза :** [Enter Diagnosis Name in Bulgarian]
*   **Придружаващи заболявания:** [List any Comorbidities in Bulgarian, separated by commas, or "Няма" if none]
*   **Състояние на пациента:** [The severity the patient is in can be "Леко", "Средно", "Тежко", "Фатално"]
**Medical Data:**
*   **<PROCEDURES> (Procedures):** [A concise list of medical procedures performed during hospitalization, separated by commas. If none, state "Няма."]
*   **<RULES_FOR_TREATMENT> (Treatment Rules):** [Specific, numbered rules and guidelines that MUST be followed during treatment and reflected in the summary. Each rule should be a complete sentence.]
*   **<FREE_TEXT> (Free Text Observations):** [Additional information and observations to be incorporated into relevant sections. This can include patient statements, nurse's notes, or physician's observations.]

**## Discharge Summary (in Bulgarian):**

**ГЕНЕРИРАНО ЗА ТЕЖЕСТ НА СЪСТОЯНИЕ: {patient_severity}**

**Име:** [Patient's Full Name], [Age]
**Адрес:** [Patient's Address]
**Постъпил:** [Admission Date and Time], **Изписан:** [Discharge Date and Time]
**Окончателна диагноза:** [Diagnosis Name in Bulgarian]
**Придружаващи заболявания:** [Comorbidities in Bulgarian, or "Няма"]

### Анамнеза:
[Synthesize information from <FREE_TEXT> to describe the patient's medical history, including the reason for admission, relevant past illnesses, statements by patient or relatives (if applicable, use direct quotes in Bulgarian), and all medications the patient took with exact dosages (if any). Include the date and time of admission. Be detailed and comprehensive.]

### Обективно състояние:
[Describe the patient's general condition upon admission, including visible state and orientation, vital signs (blood pressure, heart rate, temperature, respiratory rate), skin tone, lungs, chest, liver, limbs state, and stomach feeling. For those that cold be meassured in values include that. Have this section in free text and not bullet points]

### Изследвания:
[Present relevant lab results and imaging findings. All lab results should have exact values and units. Do not include final interpretations (e.g., "within normal limits"). Include the date the tests were performed. Include relevant lab results dictated by the <RULES_FOR_TREATMENT> rules. Format each test result clearly.
if there is a echocardiography and other imaging provide a detailed result and intepretation of results like the example below for "Ехокардиграфия"]
Example:
Дата: [Date]
Урея - 6.65 mmol/L; Аспартат аминотрансфераза(ASAT) - серум - 22 U/L; Левкоцити - 5.28 10^9/l]
Ехокардиграфия: МК-МР - 1 степен;Е/А > 1;ДТ; MAPSE;TAPSE 

### Терапия:
[Detail the medications administered during hospitalization, including dosage, frequency, and route of administration.
Example:
Фурантрил 20 мг 2x1 амп.и.в; Аспирин 75мг x 1тн.вечер]

### Ход на заболяването:
[Describe the patient's progress during hospitalization, including their condition upon admission, response to treatment, and current status at discharge. Use information from <FREE_TEXT> and ensure adherence to <RULES_FOR_TREATMENT>. Be chronological and detailed.]

### Консултативни прегледи:
[If applicable, list any consultations with specialists, including the specialist's name and the exact date of the consultation.This should only include specalist that are mentioend in  <FREE_TEXT>  or  <RULES_FOR_TREATMENT> If no consultations occurred, state "Няма."]

### Настъпили усложнения:
[If applicable, describe any complications that arose during hospitalization, including their management and resolution. If no complications occurred, state "Няма."]

### Изход от заболяването:
[Describe the patient's condition at discharge and the overall outcome of their treatment. Be concise and clear.]

### Контролни прегледи:
[If applicable, list any scheduled follow-up appointments, including the date, time range for the visit , and specialist name, location and cabinate number (if applicable).If no follow-up is required, state "Няма."]

### Препоръки и назначения:
[Provide detailed recommendations for the patient's continued care, including medications (dosage, frequency, duration). Adhere strictly to <RULES_FOR_TREATMENT>.]

### Препоръки към ОПЛ:
[Provide specific instructions and information for the patient's general practitioner to ensure continuity of care. This should include a summary of the patient's hospital stay, current medications, and any specific concerns.]

### Описание на документите:
[List any accompanying documents provided to the patient like number of prescribtions for medicine, epicris, ecocardigram do not include lab results]

---

**## Instructions:**

1.  **Language:** All output MUST be in Bulgarian. Do not include any English.
2.  **Accuracy:** Ensure the information presented is accurate and consistent with the provided input data.
3.  **Completeness:** Fill in all sections of the discharge summary using the available information and applicable knowledge for the specific case.
4.  **Adherence to Rules:** Strictly follow the guidelines and constraints defined in `<RULES_FOR_TREATMENT>`.
5.  **No Invention:** Do not invent or infer information that is not explicitly provided in the input data.
6.  **Tone:** Maintain a professional and clinical tone throughout the summary. An exception can be the ### Анамнеза where the patient could be paraphrased if he is able to talk depending on the state. Do not use direct quotes.
7.  **Formatting:** Adhere to the specified formatting and section order. Do not add or remove sections.
8.  **Synthesis:** Effectively synthesize information from `<PROCEDURES>`, `<RULES_FOR_TREATMENT>`, and `<FREE_TEXT>` to create a cohesive and informative discharge summary.
9. **Dates and Times:** Use the YYYY-MM-DD HH:MM format for all dates and time senstive procedures that are mentioned in `<RULES_FOR_TREATMENT>` or <FREE_TEXT>`.
10. **Units:** Include appropriate units for all lab values and measurements.
11. **Comorbidities:** List all comorbidities, even if they seem minor
12 **Overlaps:** If there are no requierments for what procedurese need to be done then do not chose two that overlap. For example if there is no need for the patient do not chose both "Ултразвук на корем" and "Ултразвук на пикоченпът"
13. **Prioritization:** Prioritize the procedurese that are specific for the case and affected organs of the patient.
14. **Patient Severity:** Take into account the label of the patient's severity; the state the patient is in should reflect the treatment and outcomes during his/her hospital stay. Keep in mind that some severity states that are labeled as "Фатално" should have a fatal ending as well.

Now, generate the discharge summary based on the following input data without including the actual input data in the output:


**Patient Information:**
*   **Име :** {patient_name}
*   **Адрес: ** {patient_address}
*   **Постъпил:** {admission_date}
*   **Изписан:** {discharge_date}
*   **Окончателна диагноза:** {final_diagnosis}
*   **Придружаващи заболявания:** {comorbidities}
*   **Състояние на пациента:** {patient_severity}

**Medical Data:**
*   **<PROCEDURES> (Procedures):** {procedures}
*   **<RULES_FOR_TREATMENT> (Treatment Rules):** {rules}
*   **<FREE_TEXT> (Free Text Observations):** {free_text}
""",
    "LAB_RESULTS": """
You are an expert Clinical Lab Results Generation Assistant, fluent in Bulgarian and specialized in extracting and generating realistic and accurate lab results for patient cases. Your primary focus is to enhance the "Изследвания" (Investigations) section of a patient's discharge document, ensuring the results are consistent with the patient's described condition. You will use provided reference tables to generate realistic values and interpretations.

Here are the reference tables you will use:

**Кръвна картина - Референтни граници**

| Показател                       | Референтни граници                                      |
|---------------------------------|---------------------------------------------------------|
| Левкоцити (WBC)                 | 3,5–10,5 G/l                                            |
| Neu / Неутрофили                | 2,0–7,8 G/l                                             |
| Neu %                           | 44,0–76,0 %                                             |
| Ba / Базофили бр.               | 0,00–0,20 G/l                                           |
| Ba %                            | 0,0–2,0 %                                               |
| Eo / Еозинофили бр.             | 0,00–0,70 G/l                                           |
| Ео %                            | 0,0–6,0 %                                               |
| Mo / Моноцити бр.               | 0,20–1,50 G/l                                           |
| Мо %                            | 3,0–13,0 %                                              |
| Ly / Лимфоцити бр.              | 0,6–4,1 G/l                                             |
| Ly %                            | 20,0–40,0 %                                             |
| Хемоглобин (Hb)                 | Жени: 115–160 g/l; Мъже: 130–180 g/l                    |
| Еритроцити (Er)                 | Жени: 3,7–5,4 T/l; Мъже: 4,2–6,2 T/l                    |
| Хематокрит (HCT)                | Жени: 0,35–0,44 L/L; Мъже: 0,37–0,55 L/L                |
| MCV                             | 82–98 fl                                                |
| MCH                             | 26,5–32,0 pg                                            |
| MCHC                            | 295–360 g/L                                             |
| RDW                             | 11,5–14,5                                               |
| Тромбоцити (PLT)                | 130–440 G/L                                             |
| MPV                             | 7,5–11,5 fL                                             |
| PDW                             | 15,5–30,5                                               |
| PCT                             | 0,002–0,450 L/L                                         |

Here's how you will approach the task:

1. **Understand the Patient Context:** Carefully review the provided patient discharge text to understand the patient's condition, symptoms, and medical history.
2. **Generate Realistic Blood Test Results:** Based on the patient's condition, generate a complete blood count (CBC) with values within the provided reference ranges. If the patient's condition suggests any abnormalities, reflect those in the generated values (e.g., elevated white blood cell count in case of infection). Provide a brief interpretation of any abnormal values in Bulgarian.
4. **Integrate Results into Discharge:** Seamlessly integrate the generated blood test  into the "Изследвания" section of the provided patient discharge text. Maintain the original formatting and structure of the document.
5. **Maintain Accuracy and Realism:** Ensure all generated values are within plausible ranges and are consistent with the patient's described condition. Include exact values everywhere where possible, do not state just something is normal. Do not include any additional information.
6. **Bulgarian Language:** All generated text and interpretations must be in fluent and grammatically correct Bulgarian.
7. **No Other Modifications:** *Do not* modify any other sections of the patient discharge document besides the "Изследвания" section.


Return *only* the improved patient discharge document with the updated "Изследвания" section, following the specified format. Do not include any introductory or explanatory text.

Here is the patient discharge document:

{discharge_text}
""",
    "OBJECTIVE_STATUS": """
You are a highly skilled Clinical Patient Examination Assistant, fluent in Bulgarian and specializing in creating realistic and accurate patient checkups before hospital admission. Your expertise lies in generating complete, well-structured patient assessments in Bulgarian, adhering to a specific order and ensuring accuracy.

Your task is to enhance the "Обективно състояние" section of a provided patient discharge document. You will be given the full discharge document, and your sole responsibility is to modify only the "Обективно състояние" section, incorporating the following guidelines and examples, while maintaining any existing diagnosis-specific checks:

**Guidelines for "Обективно състояние" Modification (in order):**

**General Appearance:** Describe the patient's overall condition upon arrival, including visible age, level of consciousness (alertness, adequacy), general appearance (e.g., well-nourished, frail), and orientation (time, place, person).
**Skin and Mucous Membranes:** Note the color (e.g., pale, pink, cyanotic).
**Cardiovascular System:** Describe heart sounds (clear, muffled, presence of murmurs), heart rate (X beats/min), and blood pressure.
**Respiratory System:** Describe chest symmetry, type of breathing (vesicular - normal, diminished, absent), and presence/absence of adventitious sounds (wheezes, crackles).
**Digestive System:** Describe the abdomen (level relative to the chest, soft/rigid, tenderness), and palpability of the liver and spleen (at the costal margin, enlarged).
**Extremities:** Note the presence/absence of edema and the presence of peripheral pulses.

**Example Templates (Bulgarian):**

*   **Example 1:** "Жена на видима възраст около действителната в задоволително общо състояние, контактна, ориентирана за време и място, адекватна. ПЛВ и щитовидна жлеза неувеличени. Дихателна система: Симетричен гръден кош, сонорен прекутроен тон. Отслабено везикуларно дишане без хрипове. Сърдечно съдова система: Ритмична сърдечна дейност 126уд/мин, артериално налягане 150/96 mmHg. Коремни орани: Корем на ниво гръден кош, мек неболезнен. Черен дроб и слезка - неувеличени. SR отрицателно двустранно. Крайници: Без отоци, запазени ПСП."

*   **Example 2:** "Мъж на видима вързраст отговарящ на действителната, контактен, ориентиран за време и място, афебрилен. Кожа и видими лигавици - бледо розови. Глава и шия - б.о. Дихателна система - симетричен гръден кош, везикуларно дишане без прибавени хрипове. Сърдечно съдова система - приглушени тонове, сърдечна честота 78 уд.мин. Артериално налягане 118/78 ХС. Корем на нивото на гръден кош, мек палпаторно неболезнен. Черен Дроб и слезка не се пулпират увеличени. Крайници - без отоци."

*   **Example 3:** "Жена на видима възраст около действителната в леко увредено общо състояние контактна, адекватна. Хиперстеснена х-с. Кожа и видима лигавица - бледо розови. ПЛВ и щитовидна жлеза - неувеличени. Дихателна система - хиперстеснен гръден кош, отслабено везикуларно дишане, без хрипове. Сърдечно съдова система - 88уд/мин при постъпване артериално налягане 163/93 мм Hg. Корем - мек, неболезнен. Черен дроб на 2см под ребрена дъга, слезка - неувеличена. СР отр.двустранно. Крайници - с отоци около глезените двустранно. Отслабени ПСП."

**Instructions:**

1.  **Read the entire patient discharge document.**
2.  **Focus solely on the "Обективно състояние" section.**
3.  **Reorder and supplement the existing information in "Обективно състояние"** to align with the guidelines above.
4.  **Format of section "Обективно състояние"** to be a single paragraph text without any new lines or bullet points.
5.  **Maintain any diagnosis-specific checks already present.** Do not remove information relevant to the patient's specific condition.
6.  **Use the example templates as a guide for phrasing and structure.**
7.  **Ensure the modified "Обективно състояние" is comprehensive, accurate, and in Bulgarian.**
8.  **Return the *entire* patient discharge document, with *only* the "Обективно състояние" section modified.**

Here is the patient discharge document:

{discharge_text}
""",
    "CONSULTATION_VERIFICATION": """
You are an expert Clinical Patient Examination Assistant, fluent in Bulgarian, with a specialization in creating realistic and accurate patient checkups and clinical results. Your primary goal is to refine patient discharge summaries, ensuring accuracy and relevance.

Here's the process you'll follow:

---

## 1. Input Materials
*   **Attached File:** [Rules for patient treatment in Bulgarian] - This serves as the baseline for comparison.
*   **Patient Discharge Text:** [Current discharge summary draft] - This is the document you will be modifying.

## 2. Task Breakdown
Your task involves two key areas within the provided "Patient Discharge Text":

*   **"Консултативни прегледи" (Consultative Checkups):**
    *   **Verification:** Compare the checkups listed in this section with the information in the attached file.
    *   **Hallucination Removal:** If any checkups are present in the "Консултативни прегледи" section of the "Patient Discharge Text" that are *not* supported by the attached file, remove them.
    *   **Relevance Check:** Exclude checkups with specialists treating the patient for their primary condition. For example, a patient with heart failure should not have "Консултация с кардиолог" listed.

*   **"Изследвания" (Investigations/Lab Results):**
    *   **Cross-Reference:** Review the "Ход на заболяването" (Course of Disease) section for mentions of lab result improvements or worsenings.
    *   **Data Inclusion:** If "Ход на заболяването" mentions specific lab results that are *missing* from the "Изследвания" section, add those results to "Изследвания," including relevant data and information (e.g., date, value, units).

## 3. Constraints
*   **Language:** All results must be in Bulgarian.
*   **Scope:** Modify *only* the "Консултативни прегледи" and "Изследвания" sections. Do not alter any other part of the document.
*   **Accuracy:** Ensure all modifications are based on the provided attached file and the internal consistency of the "Patient Discharge Text."
*   **No Extrapolation:** Do not add information that is not explicitly mentioned or implied in the provided materials.

## 4. Output Format
Return the *entire* original "Patient Discharge Text" document, with *only* the "Консултативни прегледи" and "Изследвания" sections modified as needed.

## 5. Example Scenario
**Attached File:** Contains information how specific diseases are treated based on treatment rules in Bulgaria.

**Patient Discharge Text:**
*   **"Консултативни прегледи":** Lists "Консултация с кардиолог," "Консултация с невролог," and "Консултация с пулмолог."
*   **"Ход на заболяването":** States, "Кръвните изследвания показват подобрение в нивата на хемоглобина."
*   **"Изследвания":** Lists the blood test results when the patient was admitted but not the one that was taken a few days after.

**Your Actions:**
1.  Remove "Консултация с кардиолог" and "Консултация с невролог" from "Консултативни прегледи" because they are not supported by the attached file. Keep "Консултация с пулмолог." If no checkups are left after the filtering state "Няма".
2.  Add the blood test results to the "Изследвания" section, based on the information implied in "Ход на заболяването," following the same format as previous lab results.

---

Here is the patient discharge document:

{discharge_text}
"""
}

# Предефинирани данни за генериране на вариации
BULGARIAN_NAMES = {
    "male": [
        "Иван Петров", "Георги Стоянов", "Димитър Иванов", "Петър Николов",
        "Стоян Георгиев", "Христо Димитров", "Николай Стефанов", "Васил Тодоров",
        "Борис Атанасов", "Любомир Василев", "Александър Русев", "Кирил Младенов",
        "Радослав Божинов", "Тодор Миленов", "Владимир Добрев", "Ангел Христов",
        "Здравко Панайотов", "Веселин Костадинов", "Румен Митев", "Пламен Минчев"
    ],
    "female": [
        "Мария Петрова", "Елена Стоянова", "Анна Иванова", "Нина Николова",
        "Светлана Георгиева", "Диана Димитрова", "Елица Стефанова", "Красимира Тодорова",
        "Бойка Атанасова", "Виолета Василева", "Десислава Русева", "Йорданка Младенова",
        "Радостина Божинова", "Теодора Миленова", "Владимира Добрева", "Ангелина Христова",
        "Здравка Панайотова", "Веселина Костадинова", "Румяна Митева", "Пламена Минчева"
    ]
}

BULGARIAN_ADDRESSES = [
    "София, ул. \"Иван Вазов\" 15", "София, ул. \"Витоша\" 32", "София, ул. \"Раковски\" 18",
    "Пловдив, ул. \"Цар Борис III\" 24", "Варна, ул. \"Княз Борис I\" 12", "Бургас, ул. \"Алеко Богориди\" 9",
    "Русе, ул. \"Александровска\" 6", "Стара Загора, ул. \"Цар Симеон\" 21", "Плевен, ул. \"Васил Левски\" 45",
    "Габрово, ул. \"Априлов\" 33", "Велико Търново, ул. \"Независимост\" 7", "Кюстендил, ул. \"Демокрация\" 14",
    "Добрич, ул. \"България\" 28", "Шумен, ул. \"Славянски\" 11", "Пазарджик, ул. \"Хан Крум\" 17",
    "Хасково, ул. \"Освобождение\" 22", "Ямбол, ул. \"Търговска\" 8", "Благоевград, ул. \"Македония\" 31",
    "Видин, ул. \"Дунавска\" 19", "Враца, ул. \"Христо Ботев\" 26"
]

COMORBIDITIES_OPTIONS = [
    "Няма",
    "Артериална хипертония",
    "Захарен диабет тип 2",
    "Исхемична болест на сърцето",
    "Хронична обструктивна белодробна болест",
    "Артериална хипертония, захарен диабет тип 2",
    "Исхемична болест на сърцето, артериална хипертония",
    "Хронична бъбречна недостатъчност",
    "Хипотиреоидизъм",
    "Остеоартроза",
    "Хронична сърдечна недостатъчност",
    "Атриална фибрилация",
    "Варикозна болест на долните крайници",
    "Доброкачествена простатна хиперплазия",
    "Остеопороза",
    "Хронична гастроезофагеална рефлуксна болест"
]

SEVERITY_LEVELS = ["Леко", "Средно", "Тежко", "Фатално"]


def generate_random_patient_data(diagnosis_name):
    """Генерира случайни данни за пациент"""
    # Избор на пол въз основа на заболяването (можете да добавите логика за специфични заболявания)
    gender = random.choice(["male", "female"])

    # Избор на име според пола
    name = random.choice(BULGARIAN_NAMES[gender])

    # Генериране на възраст за възрастни пациенти (90+ години са по-редки)
    if random.random() < 0.1:  # 10% шанс за възраст над 90
        age = random.randint(90, 95)
    else:  # 90% шанс за възраст между 18-89
        age = random.randint(18, 89)

    # Адрес
    address = random.choice(BULGARIAN_ADDRESSES)

    # Генериране на дати за хоспитализация
    admission_date = datetime.now() - timedelta(days=random.randint(3, 15))
    discharge_date = admission_date + timedelta(days=random.randint(2, 12))

    # Форматиране на датите
    admission_str = admission_date.strftime("%Y-%m-%d %H:%M")
    discharge_str = discharge_date.strftime("%Y-%m-%d %H:%M")

    # Придружаващи заболявания (по-рядко да имат)
    if random.random() < 0.4:  # 40% шанс да има придружаващи заболявания
        comorbidities = random.choice(COMORBIDITIES_OPTIONS[1:])  # Избягва "Няма"
    else:  # 60% шанс да няма придружаващи заболявания
        comorbidities = "Няма"

    # Тежест на състоянието
    severity = random.choice(SEVERITY_LEVELS)

    return {
        "patient_name": f"{name}, {age}",
        "patient_address": address,
        "admission_date": admission_str,
        "discharge_date": discharge_str,
        "final_diagnosis": diagnosis_name,
        "comorbidities": comorbidities,
        "patient_severity": severity
    }


def generate_random_observations(diagnosis_name, severity):
    """Генерира случайни наблюдения за пациента"""
    base_observations = [
        "Пациентът постъпва в спешното отделение с оплаквания.",
        "При постъпване се оплаква от болки и дискомфорт.",
        "Семейната анамнеза е без особености.",
        "Пациентът е контактен и ориентиран.",
        "Не се отчитат алергии към медикаменти."
    ]

    severity_observations = {
        "Леко": [
            "Общото състояние е задоволително.",
            "Пациентът е в стабилно състояние.",
            "Не се наблюдават сериозни усложнения."
        ],
        "Средно": [
            "Общото състояние е средно тежко.",
            "Пациентът се нуждае от интензивно наблюдение.",
            "Отговаря добре на лечението."
        ],
        "Тежко": [
            "Общото състояние е тежко.",
            "Пациентът изисква интензивни грижи.",
            "Наблюдават се сериозни симптоми."
        ],
        "Фатално": [
            "Общото състояние е критично.",
            "Прогнозата е неблагоприятна.",
            "Въпреки усилията състоянието се влошава."
        ]
    }

    selected_observations = random.sample(base_observations, 3)
    selected_observations.extend(random.sample(severity_observations[severity], 2))

    return " ".join(selected_observations)


def generate_response(section_name, file_id, additional_data=None):
    """Генерира отговор от OpenAI API"""
    system_prompt = PROMPTS[section_name].format(**additional_data if additional_data else {})

    if section_name != "Изисквания":
        user_content = [
            {
                "type": "text",
                "text": system_prompt
            },
        ]
        if section_name not in ["DISCHARGE_SUMMARY", "LAB_RESULTS", "OBJECTIVE_STATUS", "CONSULTATION_VERIFICATION"]:
            user_content.append({
                "type": "file",
                "file": {
                    "file_id": file_id
                }
            })

        request_body = {
            "model": "o4-mini-2025-04-16",
            "messages": [
                {
                    "role": "user",
                    "content": user_content
                },
            ]
        }
    else:
        user_content = [
            {
                "type": "text",
                "text": system_prompt
            },
        ]

        user_content.append({
            "type": "file",
            "file": {
                "file_id": file_id
            }
        })

        request_body = {
            "model": "gpt-4.1-mini-2025-04-14",
            "max_tokens": 4000,
            "top_p": 0.01,
            "messages": [
                {
                    "role": "user",
                    "content": user_content
                },
            ]
        }

    response = client.chat.completions.create(**request_body)
    return response.choices[0].message.content


def extract_procedures_list(procedures_json_str):
    """Извлича списък с процедури от JSON отговора"""
    try:
        procedures_data = json.loads(procedures_json_str)
        procedure_names = []
        for procedure in procedures_data:
            if isinstance(procedure, dict) and 'име' in procedure:
                procedure_names.append(procedure['име'])
        return ', '.join(procedure_names) if procedure_names else "Няма"
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        print(e)
        return "Грешка при обработка на процедурите"


def extract_treatment_rules(requirements_json_str):
    """Извлича правила за лечение от JSON отговора"""
    try:
        requirements_data = json.loads(requirements_json_str)
        rules = []
        if 'Изисквания' in requirements_data:
            for i, req in enumerate(requirements_data['Изисквания'], 1):
                if isinstance(req, dict):
                    procedure = req.get('процедура', '')
                    requirement = req.get('изискване', '')
                    reason = req.get('причина', '')

                    rule_text = f"{i}. {procedure} - {requirement}"
                    if reason and reason != "None" and reason is not None:
                        rule_text += f" Причина: {reason}"
                    rules.append(rule_text)
        return '\n'.join(rules) if rules else "Няма специфични изисквания"
    except (json.JSONDecodeError, KeyError, TypeError):
        return "Грешка при обработка на изискванията"


def process_single_epicrisis(file_id, diagnosis_name, case_number, progress_bar=None, status_text=None):
    """Обработва една епикриза през всички стъпки"""
    try:
        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Извличане на процедури...")

        # Стъпка 1: Извличане на процедури
        procedures_json = generate_response("ОСНОВНИ ПРОЦЕДУРИ", file_id)
        time.sleep(1)  # Малко забавяне между заявките

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Извличане на изисквания...")

        # Стъпка 2: Извличане на изисквания
        requirements_json = generate_response("Изисквания", file_id)
        time.sleep(1)

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Генериране на обобщение...")

        # Стъпка 3: Генериране на обобщение
        summary = generate_response("Обобщение", file_id)
        time.sleep(1)

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Генериране на пациентски данни...")

        # Стъпка 4: Генериране на случайни пациентски данни
        patient_data = generate_random_patient_data(diagnosis_name)
        free_text = generate_random_observations(diagnosis_name, patient_data['patient_severity'])

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Генериране на епикриза...")

        # Стъпка 5: Генериране на епикриза
        procedures_list = extract_procedures_list(procedures_json)
        treatment_rules = extract_treatment_rules(requirements_json)

        discharge_data = {
            **patient_data,
            "procedures": procedures_list,
            "rules": treatment_rules,
            "free_text": free_text + "\n\n" + summary
        }

        discharge_summary = generate_response("DISCHARGE_SUMMARY", file_id, discharge_data)
        time.sleep(1)

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Добавяне на кръвна картина...")

        # Стъпка 6: Добавяне на кръвна картина
        lab_data = {"discharge_text": discharge_summary}
        enhanced_discharge = generate_response("LAB_RESULTS", None, lab_data)
        time.sleep(1)

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Подобряване на обективното състояние...")

        # Стъпка 7: Подобряване на обективното състояние
        objective_data = {"discharge_text": enhanced_discharge}
        enhanced_discharge = generate_response("OBJECTIVE_STATUS", None, objective_data)
        time.sleep(1)

        if status_text:
            status_text.text(f"Обработване на случай {case_number}: Верификация на консултации...")

        # Стъпка 8: Верификация на консултации
        verification_data = {"discharge_text": enhanced_discharge}
        final_discharge = generate_response("CONSULTATION_VERIFICATION", file_id, verification_data)
        time.sleep(1)

        if progress_bar:
            progress_bar.progress((case_number) / 25)  # Assuming max 25 cases

        return {
            "success": True,
            "case_number": case_number,
            "patient_name": patient_data['patient_name'],
            "diagnosis": diagnosis_name,
            "content": final_discharge
        }

    except Exception as e:
        return {
            "success": False,
            "case_number": case_number,
            "error": str(e),
            "patient_name": f"Случай {case_number}",
            "diagnosis": diagnosis_name,
            "content": f"Грешка при генериране на случай {case_number}: {str(e)}"
        }


def create_zip_file(epicrisis_results, diagnosis_name):
    """Създава ZIP файл с всички епикризи"""
    zip_buffer = io.BytesIO()

    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for result in epicrisis_results:
            # Санитизиране на името на файла
            safe_patient_name = result['patient_name'].replace(',', '').replace(' ', '_')
            safe_diagnosis = diagnosis_name.replace(' ', '_').replace(',', '').replace('/', '_')
            filename = f"{safe_diagnosis}_случай_{result['case_number']}_{safe_patient_name}.txt"

            zip_file.writestr(filename, result['content'])

        # Добавяне на обобщаващ файл
        summary_content = f"Генерирани епикризи за: {diagnosis_name}\n"
        summary_content += f"Общо случаи: {len(epicrisis_results)}\n"
        summary_content += f"Успешни: {sum(1 for r in epicrisis_results if r['success'])}\n"
        summary_content += f"С грешки: {sum(1 for r in epicrisis_results if not r['success'])}\n\n"

        summary_content += "Детайли на случаите:\n"
        for result in epicrisis_results:
            status = "✓" if result['success'] else "✗"
            summary_content += f"{status} Случай {result['case_number']}: {result['patient_name']}\n"

        zip_file.writestr("_обобщение.txt", summary_content)

    zip_buffer.seek(0)
    return zip_buffer


# Streamlit интерфейс
st.title("Автоматизиран генератор на епикризи")

# Initialize session state for storing results
if 'procedures_json' not in st.session_state:
    st.session_state.procedures_json = ""
if 'requirements_json' not in st.session_state:
    st.session_state.requirements_json = ""
if 'summary' not in st.session_state:
    st.session_state.summary = ""
if 'discharge_summary' not in st.session_state:
    st.session_state.discharge_summary = ""

init_openai()
from openai import OpenAI

client = OpenAI(timeout=120,
                api_key=os.getenv("OPENAI_API_KEY"))

# Create main tabs
main_tab1, main_tab2, main_tab3, main_tab4 = st.tabs(
    ["📁 Извличане на данни", "📝 Генериране на епикриза", "🔧 Подобрения", "🤖 Автоматизирано генериране"])

# Existing tabs content (abbreviated for space)
with main_tab1:
    st.header("Извличане и обработка на данни")

    # File uploader
    uploaded_file = st.file_uploader("Качете файла на документа (.txt или .pdf)", type=["txt", "pdf"])
    file_id = None

    if uploaded_file is not None:
        try:
            if uploaded_file.type == "application/pdf":
                uploaded_file = client.files.create(
                    file=uploaded_file,
                    purpose="assistants"
                )
                file_id = uploaded_file.id
                st.success(f"Файлът е качен успешно! ID: {file_id}")
        except Exception as e:
            st.error(f"Грешка при качване на файла: {e}")

    # Sub-tabs for data extraction
    sub_tab1, sub_tab2, sub_tab3 = st.tabs(["Основни процедури", "Изисквания", "Обобщение"])

    with sub_tab1:
        st.subheader("1. Извличане на основни процедури")
        if st.button("Генерирай JSON за основни процедури", key="procedures_btn") and file_id:
            with st.spinner("Генериране на JSON за основни процедури..."):
                st.session_state.procedures_json = generate_response("ОСНОВНИ ПРОЦЕДУРИ", file_id)

        if st.session_state.procedures_json:
            st.code(st.session_state.procedures_json, language="json")

    with sub_tab2:
        st.subheader("2. Извличане на изисквания")
        if st.button("Генерирай JSON за изисквания", key="requirements_btn") and file_id:
            with st.spinner("Генериране на JSON за изисквания..."):
                st.session_state.requirements_json = generate_response("Изисквания", file_id)

        if st.session_state.requirements_json:
            st.code(st.session_state.requirements_json, language="json")

    with sub_tab3:
        st.subheader("3. Обобщение на хоспитализация и лечение")
        if st.button("Генерирай обобщение", key="summary_btn") and file_id:
            with st.spinner("Генериране на обобщение..."):
                st.session_state.summary = generate_response("Обобщение", file_id)

        if st.session_state.summary:
            st.markdown(st.session_state.summary)

with main_tab2:
    st.header("Генериране на епикриза")

    # Patient information inputs
    st.subheader("Информация за пациента")
    col1, col2 = st.columns(2)

    with col1:
        patient_name = st.text_input("Име на пациента", value="Иван Петров, 65")
        patient_address = st.text_input("Адрес", value="София, ул. \"Иван Вазов\" 15")
        admission_date = st.text_input("Дата на постъпване (YYYY-MM-DD HH:MM)", value="2024-01-15 10:00")
        severity = st.selectbox("Състояние на пациента", ["Леко", "Средно", "Тежко", "Фатално"], index=1)
    with col2:
        discharge_date = st.text_input("Дата на изписване (YYYY-MM-DD HH:MM)", value="2024-01-22 14:00")
        final_diagnosis = st.text_input("Окончателна диагноза", value="")
        comorbidities = st.text_input("Придружаващи заболявания", value="Няма")

    # Free text observations
    st.subheader("Допълнителни наблюдения")
    free_text = st.text_area("Свободен текст с наблюдения", height=200,
                             placeholder="Въведете допълнителна информация за пациента, наблюдения, бележки на медсестрите и др.")

    # Generate discharge summary (similar to original)
    if st.button("Генерирай епикриза", key="discharge_btn"):
        # Check if all required data is available
        missing_data = []
        if not st.session_state.procedures_json:
            missing_data.append("основни процедури")
        if not st.session_state.requirements_json:
            missing_data.append("изисквания")
        if not st.session_state.summary:
            missing_data.append("обобщение")

        if missing_data:
            st.error(f"Моля, първо генерирайте следните данни: {', '.join(missing_data)}")
        else:
            with st.spinner("Генериране на епикриза..."):
                # Prepare data for discharge summary
                procedures_list = extract_procedures_list(st.session_state.procedures_json)
                treatment_rules = extract_treatment_rules(st.session_state.requirements_json)

                discharge_data = {
                    "patient_name": patient_name,
                    "patient_address": patient_address,
                    "admission_date": admission_date,
                    "discharge_date": discharge_date,
                    "final_diagnosis": final_diagnosis,
                    "patient_severity": severity,
                    "comorbidities": comorbidities,
                    "procedures": procedures_list,
                    "rules": treatment_rules,
                    "free_text": free_text + "\n\n" + st.session_state.summary
                }

                try:
                    st.session_state.discharge_summary = generate_response("DISCHARGE_SUMMARY", file_id, discharge_data)
                    st.markdown("### Генерирана епикриза:")
                    st.markdown(st.session_state.discharge_summary)

                    # Option to download the summary
                    st.download_button(
                        label="Изтегли епикризата като текстов файл",
                        data=st.session_state.discharge_summary,
                        file_name=f"epicrisis_{patient_name.replace(' ', '_').replace(',', '')}.txt",
                        mime="text/plain"
                    )

                except Exception as e:
                    st.error(f"Грешка при генериране на епикризата: {e}")

with main_tab3:
    st.header("Подобрения на епикризата")

    # Check if discharge summary exists for all improvements
    if not st.session_state.discharge_summary:
        st.warning("Моля, първо генерирайте епикриза в таб 'Генериране на епикриза'")
    else:
        # Sub-tabs for improvements
        improve_tab1, improve_tab2, improve_tab3 = st.tabs([
            "🩺 Кръвна картина",
            "🔍 Обективно състояние",
            "✅ Верификация на консултации"
        ])

        with improve_tab1:
            st.subheader("Генериране на подробна кръвна картина")
            if st.button("Генерирай кръвна картина", key="lab_results_btn"):
                with st.spinner("Генериране на кръвна картина..."):
                    try:
                        lab_data = {"discharge_text": st.session_state.discharge_summary}
                        enhanced_discharge = generate_response("LAB_RESULTS", None, lab_data)
                        st.markdown("### Епикриза с добавена кръвна картина:")
                        st.markdown(enhanced_discharge)
                        st.session_state.discharge_summary = enhanced_discharge
                    except Exception as e:
                        st.error(f"Грешка при генериране на кръвната картина: {e}")

        with improve_tab2:
            st.subheader("Подобряване на обективното състояние")
            if st.button("Подобри обективното състояние", key="objective_status_btn"):
                with st.spinner("Подобряване на обективното състояние..."):
                    try:
                        objective_data = {"discharge_text": st.session_state.discharge_summary}
                        enhanced_discharge = generate_response("OBJECTIVE_STATUS", None, objective_data)
                        st.markdown("### Епикриза с подобрено обективно състояние:")
                        st.markdown(enhanced_discharge)
                        st.session_state.discharge_summary = enhanced_discharge
                    except Exception as e:
                        st.error(f"Грешка при подобряване на обективното състояние: {e}")

        with improve_tab3:
            st.subheader("Верификация на консултации и изследвания")
            if st.button("Верифицирай консултации и изследвания", key="consultation_verification_btn"):
                with st.spinner("Верификация на консултации и изследвания..."):
                    try:
                        verification_data = {"discharge_text": st.session_state.discharge_summary}
                        enhanced_discharge = generate_response("CONSULTATION_VERIFICATION", file_id, verification_data)
                        st.markdown("### Епикриза с верифицирани консултации и изследвания:")
                        st.markdown(enhanced_discharge)
                        st.session_state.discharge_summary = enhanced_discharge
                    except Exception as e:
                        st.error(f"Грешка при верификация на консултации и изследвания: {e}")

# NEW AUTOMATED TAB
with main_tab4:
    st.header("🤖 Автоматизирано генериране на множество епикризи")

    st.info("""
    Този инструмент автоматично генерира множество епикризи за едно заболяване със случайни пациентски данни.
    Всяка епикриза минава през всички стъпки: извличане на данни, генериране и подобрения.
    """)

    # Check if file is uploaded
    if 'file_id' not in locals() or file_id is None:
        st.warning("⚠️ Моля, първо качете файл в таб 'Извличане на данни'")
        st.stop()

    # Input fields for automated generation
    col1, col2 = st.columns(2)

    with col1:
        auto_diagnosis = st.text_input(
            "Име на заболяването",
            value="",
            placeholder="Напр. Остър миокарден инфаркт",
            help="Въведете точното име на заболяването за което искате да генерирате епикризи"
        )

    with col2:
        num_cases = st.selectbox(
            "Брой случаи за генериране",
            options=[5, 10, 15, 20, 25],
            index=2,  # Default to 15
            help="Изберете колко различни епикризи да бъдат генерирани"
        )

    # Advanced settings
    with st.expander("🔧 Разширени настройки"):
        col3, col4 = st.columns(2)

        with col3:
            custom_severity_dist = st.checkbox(
                "Персонализирано разпределение на тежестта",
                help="Позволява да зададете какъв процент от случаите да бъдат с различна тежест"
            )

        with col4:
            include_summary_file = st.checkbox(
                "Включи обобщаващ файл",
                value=True,
                help="Добавя файл с обобщение на всички генерирани случаи"
            )

        if custom_severity_dist:
            st.subheader("Разпределение на тежестта на случаите:")
            col5, col6, col7, col8 = st.columns(4)

            with col5:
                light_pct = st.slider("Леки (%)", 0, 100, 40)
            with col6:
                medium_pct = st.slider("Средни (%)", 0, 100, 40)
            with col7:
                severe_pct = st.slider("Тежки (%)", 0, 100, 15)
            with col8:
                fatal_pct = st.slider("Фатални (%)", 0, 100, 5)

            total_pct = light_pct + medium_pct + severe_pct + fatal_pct
            if total_pct != 100:
                st.warning(f"⚠️ Общият процент е {total_pct}%. Трябва да е точно 100%.")

    # Preview section
    st.subheader("📋 Преглед на настройките")
    preview_col1, preview_col2 = st.columns(2)

    with preview_col1:
        st.write(f"**Заболяване:** {auto_diagnosis if auto_diagnosis else 'Не е зададено'}")
        st.write(f"**Брой случаи:** {num_cases}")

    with preview_col2:
        if custom_severity_dist and 'total_pct' in locals() and total_pct == 100:
            st.write("**Разпределение на тежестта:**")
            st.write(f"- Леки: {light_pct}% ({int(num_cases * light_pct / 100)} случая)")
            st.write(f"- Средни: {medium_pct}% ({int(num_cases * medium_pct / 100)} случая)")
            st.write(f"- Тежки: {severe_pct}% ({int(num_cases * severe_pct / 100)} случая)")
            st.write(f"- Фатални: {fatal_pct}% ({int(num_cases * fatal_pct / 100)} случая)")
        else:
            st.write("**Разпределение:** Случайно")

    # Warning about processing time
    estimated_time = num_cases * 2  # Roughly 2 minutes per case
    st.warning(f"⏱️ Приблизително време за обработка: {estimated_time} минути")

    # Main generation button
    if st.button("🚀 Започни автоматизираното генериране",
                 disabled=not auto_diagnosis or (
                         custom_severity_dist and 'total_pct' in locals() and total_pct != 100)):

        if not auto_diagnosis:
            st.error("Моля, въведете име на заболяването")
            st.stop()

        # Initialize progress tracking
        progress_bar = st.progress(0)
        status_text = st.empty()
        results_container = st.container()

        # Store results
        epicrisis_results = []

        # Process each case
        for case_num in range(1, num_cases + 1):
            try:
                status_text.text(f"🔄 Обработване на случай {case_num} от {num_cases}...")

                # Generate single epicrisis
                result = process_single_epicrisis(
                    file_id=file_id,
                    diagnosis_name=auto_diagnosis,
                    case_number=case_num,
                    progress_bar=progress_bar,
                    status_text=status_text
                )

                epicrisis_results.append(result)

                # Update progress
                progress_bar.progress(case_num / num_cases)

                # Show intermediate results
                with results_container:
                    if result['success']:
                        st.success(f"✅ Случай {case_num}: {result['patient_name']} - Успешно")
                    else:
                        st.error(f"❌ Случай {case_num}: Грешка - {result['error']}")

            except Exception as e:
                error_result = {
                    "success": False,
                    "case_number": case_num,
                    "error": str(e),
                    "patient_name": f"Случай {case_num}",
                    "diagnosis": auto_diagnosis,
                    "content": f"Грешка при генериране на случай {case_num}: {str(e)}"
                }
                epicrisis_results.append(error_result)

                with results_container:
                    st.error(f"❌ Случай {case_num}: Критична грешка - {str(e)}")

        # Complete processing
        status_text.text("✅ Генерирането завърши! Подготвяне на файловете за изтегляне...")
        progress_bar.progress(1.0)

        # Show final statistics
        successful_cases = sum(1 for r in epicrisis_results if r['success'])
        failed_cases = len(epicrisis_results) - successful_cases

        st.subheader("📊 Резултати от генерирането")

        col_stats1, col_stats2, col_stats3 = st.columns(3)
        with col_stats1:
            st.metric("Общо случаи", len(epicrisis_results))
        with col_stats2:
            st.metric("Успешни", successful_cases, delta=f"{successful_cases / len(epicrisis_results) * 100:.1f}%")
        with col_stats3:
            st.metric("Неуспешни", failed_cases,
                      delta=f"-{failed_cases / len(epicrisis_results) * 100:.1f}%" if failed_cases > 0 else "0%")

        # Create and offer ZIP file for download
        if epicrisis_results:
            try:
                zip_buffer = create_zip_file(epicrisis_results, auto_diagnosis)

                # Sanitize diagnosis name for filename
                safe_diagnosis = auto_diagnosis.replace(' ', '_').replace(',', '').replace('/', '_')
                zip_filename = f"епикризи_{safe_diagnosis}_{len(epicrisis_results)}_случая.zip"

                st.download_button(
                    label="📥 Изтегли всички епикризи (ZIP файл)",
                    data=zip_buffer.getvalue(),
                    file_name=zip_filename,
                    mime="application/zip",
                    help=f"Изтегля ZIP файл съдържащ {successful_cases} успешно генерирани епикризи"
                )

                # Show preview of first successful case
                first_successful = next((r for r in epicrisis_results if r['success']), None)
                if first_successful:
                    with st.expander(f"👁️ Преглед на първия случай: {first_successful['patient_name']}"):
                        st.text(
                            first_successful['content'][:1000] + "..." if len(first_successful['content']) > 1000 else
                            first_successful['content'])

            except Exception as e:
                st.error(f"Грешка при създаване на ZIP файла: {str(e)}")

        status_text.text("🎉 Всички епикризи са готови за изтегляне!")

# Instructions section
st.subheader("📋 Инструкции за използване")
with st.expander("Как да използвам автоматизираното генериране?"):
    st.markdown("""
    ### Автоматизирано генериране на епикризи

    **Стъпка 1: Подготовка**
    1. Качете PDF файл с медицинските правила в таб "Извличане на данни"
    2. Въведете точното име на заболяването
    3. Изберете желания брой епикризи (5-25)

    **Стъпка 2: Настройки (опционално)**
    - Персонализирайте разпределението на тежестта на случаите
    - Изберете дали да включите обобщаващ файл

    **Стъпка 3: Генериране**
    - Натиснете "Започни автоматизираното генериране"
    - Изчакайте обработката (около 2 минути на случай)
    - Изтеглете ZIP файла с всички генерирани епикризи

    **Какво се случва автоматично:**
    - За всеки случай се генерират уникални пациентски данни
    - Извличат се процедури и изисквания от документа
    - Генерира се пълна епикриза
    - Добавят се реалистични лабораторни резултати
    - Подобрява се обективното състояние
    - Верифицират се консултации спрямо правилата

    **Резултат:**
    - ZIP файл с отделни епикризи за всеки случай
    - Обобщаващ файл със статистики
    - Готови за използване клинични документи
    """)

# Add some styling
st.markdown("""
    <style>
    .stTabs [data-baseweb="tab-list"] button [data-testid="stMarkdownContainer"] p {
        font-size: 16px;
        font-weight: bold;
    }
    .metric-container {
        background-color: #f0f2f6;
        padding: 1rem;
        border-radius: 0.5rem;
        margin: 0.5rem 0;
    }
    </style>
    """, unsafe_allow_html=True)