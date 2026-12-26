#!/usr/bin/env bash
# Step 1: download BA resources as-is (no parsing, no cleaning).
# Usage: bash scripts/download_raw.sh
# Output: data/raw/*.pdf  +  data/raw/download_log.tsv
set -u
OUT="${RAW_DOCS_DIR:-data/raw}"
mkdir -p "$OUT"
LOG="$OUT/download_log.tsv"
printf "id\tstatus\tbytes\tfilename\tsource_url\n" > "$LOG"

# id|filename|type|url
SOURCES='
#SKIPPED 01|umich_ba_for_depression.pdf|https://medicine.umich.edu/sites/default/files/content/downloads/Behavioral-Activation-for-Depression.pdf
02|cci_wa_depression_worksheet_02_ba.pdf|https://www.cci.health.wa.gov.au/~/media/CCI/Mental%20Health%20Professionals/Depression/Depression%20Worksheets/Depression%20Worksheet%20-%2002%20-%20Behavioural%20Activation.pdf
03|ubc_allard_ba_tips_worksheet.pdf|https://allard.ubc.ca/sites/default/files/2021-10/Behavioral%20Activation%20tips%20and%20worksheet.pdf
04|warwick_get_active_feel_good.pdf|https://warwick.ac.uk/services/dc/training/pgr/phd_wellbeing/ba_control.pdf
#SKIPPED 05|berkshire_nhs_ltc_ba_workbook.pdf|https://talkingtherapies.berkshirehealthcare.nhs.uk/media/110205777/ltc_05_ba-workbook_sept2025_final.pdf
06|elft_nhs_behavioural_activation.pdf|https://www.elft.nhs.uk/sites/default/files/2022-05/behavioural-activation.pdf
07|flinders_behavioural_activation.pdf|https://www.flinders.edu.au/content/dam/documents/engage/community/cbt/2-behavioural-activation.pdf
08|exeter_bacpac_jane.pdf|https://cedar.exeter.ac.uk/v8media/facultysites/hls/cedar/resources/BAcPAc_Jane_Final_2.pdf
#SKIPPED 09|exeter_ba_adaptation_nhse_covid.pdf|https://lifesciences.exeter.ac.uk/media/universityofexeter/schoolofpsychology/cedar/documents/BA_adaptation_for_NHS-E_during_Covid-19_May_2020_v.2.pdf
#SKIPPED 10|cobra_ba_clinical_manual_ncbi.pdf|https://www.ncbi.nlm.nih.gov/books/NBK448292/bin/10-50-14-app7.pdf
11|leeds_bam_manual_2016.pdf|https://medicinehealth.leeds.ac.uk/download/downloads/id/290/ba-m-manual-february-2016.pdf
12|va_living_with_purpose_provider.pdf|https://www.mirecc.va.gov/VISN16/docs/Living_With_Purpose_Provider_Brochure.pdf
13|va_mybriefcbt_provider_manual.pdf|https://mirecc.va.gov/MIRECC/visn16/docs/mybriefcbt-provider-manual.pdf
14|cisss_get_active_mark.pdf|https://www.cisss-lanaudiere.gouv.qc.ca/fileadmin/internet/cisss_lanaudiere/Professionnels/PQPTM/Get_active_Mark.pdf
#SKIPPED 15|muni_basic_rationale_ba.pdf|https://is.muni.cz/el/fss/jaro2023/PSYn5801/1_Basic_rationale_of_behavioural_activation_and_other_low_intensity_treatments_.pdf
#SKIPPED 16|muni_practical_methodology_ba.pdf|https://is.muni.cz/el/fss/jaro2023/PSYn5801/3_The_practical_methodology_of_behavioural_activation_and_other_low-intensity_CBT_skills.pdf
17|va_living_with_purpose_workbook.pdf|https://www.mirecc.va.gov/VISN16/docs/Living_With_Purpose.pdf
18|va_cbt_depression_therapist_manual.pdf|https://www.mirecc.va.gov/docs/CBT-D_Manual_Depression.pdf
19|va_cbt_strategies_guide.pdf|https://mirecc.va.gov/mirecc/visn16/docs/cbt-strategies-guide.pdf
20|hap_eswatini_counsellor_manual.pdf|https://comdis-hsd.leeds.ac.uk/wp-content/uploads/sites/50/2019/09/Swazi-HAP-training-manual-10122018.pdf
21|cci_back_from_the_bluez_02_behavioural_strategies.pdf|https://www.cci.health.wa.gov.au/~/media/CCI/Consumer%20Modules/Back%20from%20The%20Bluez/Back%20from%20the%20Bluez%20-%2002%20-%20Behavioural%20Strategies.pdf
22|abct_behavioral_activation_factsheet.pdf|https://www.abct.org/wp-content/uploads/2024/04/BehavioralActivation.pdf
'

echo "$SOURCES" | grep -v '^#' | while IFS='|' read -r id name url; do
  [ -z "$id" ] && continue
  dest="$OUT/${id}_${name}"
  if head -c 5 "$dest" 2>/dev/null | grep -q "%PDF"; then          # already here: a second run only fetches what is missing
    printf "%s\t%s\t%s\t%s\t%s\n" "$id" "OK" "$(wc -c < "$dest")" "${id}_${name}" "$url" | tee -a "$LOG"
    continue
  fi
  code=$(curl -sS -L --max-time 120 -A "Mozilla/5.0" -o "$dest" -w "%{http_code}" "$url" 2>/dev/null)
  size=$(wc -c < "$dest" 2>/dev/null || echo 0)
  if [ "$code" = "200" ] && head -c 5 "$dest" | grep -q "%PDF"; then
    status="OK"
  else
    status="FAIL(http=$code)"; rm -f "$dest"
  fi
  printf "%s\t%s\t%s\t%s\t%s\n" "$id" "$status" "$size" "${id}_${name}" "$url" | tee -a "$LOG"
done
