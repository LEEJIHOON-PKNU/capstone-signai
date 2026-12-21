const SHEET_EVENTS = 'events';
const SHEET_SUMMARY = 'summary';
const SHEET_LOGS = 'logs';
const DRIVE_LOG_FOLDER = 'SignAI_Dataset_Logs';

const HEADERS = [
  'timestamp',
  'event',
  'participant',
  'posture',
  'label',
  'category',
  'session_index',
  'status',
  'rows',
  'duration_seconds',
  'quality_ok',
  'quality_issues',
  'file_name',
  'port',
  'device_hz',
  'local_count',
  'label_target_count',
  'app_version',
  'machine_id',
  'note',
];

const LOG_HEADERS = HEADERS.concat([
  'log_level',
  'detail_type',
  'action',
  'client_time',
  'page_step',
  'browser',
  'details_json',
]);

function expectedToken_() {
  return PropertiesService.getScriptProperties().getProperty('SIGNAI_TOKEN') || '';
}

function checkToken_(token) {
  const expected = expectedToken_();
  if (expected && token !== expected) {
    throw new Error('invalid token');
  }
}

function sheet_(name) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sh = ss.getSheetByName(name);
  if (!sh) {
    sh = ss.insertSheet(name);
  }
  return sh;
}

function ensureHeaders_(sh, headers) {
  const width = headers.length;
  const values = sh.getRange(1, 1, 1, width).getValues()[0];
  const same = headers.every((header, index) => values[index] === header);
  if (!same) {
    sh.getRange(1, 1, 1, width).setValues([headers]);
    sh.setFrozenRows(1);
  }
}

function readJson_(e) {
  if (!e || !e.postData || !e.postData.contents) {
    return {};
  }
  return JSON.parse(e.postData.contents);
}

function json_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function appendEvent_(payload) {
  const sh = sheet_(SHEET_EVENTS);
  ensureHeaders_(sh, HEADERS);
  const row = HEADERS.map((key) => payload[key] === undefined ? '' : payload[key]);
  sh.appendRow(row);
}

function appendLogSheet_(payload) {
  const sh = sheet_(SHEET_LOGS);
  ensureHeaders_(sh, LOG_HEADERS);
  const row = LOG_HEADERS.map((key) => payload[key] === undefined ? '' : payload[key]);
  sh.appendRow(row);
}

function spreadsheetParentFolder_() {
  try {
    const file = DriveApp.getFileById(SpreadsheetApp.getActiveSpreadsheet().getId());
    const parents = file.getParents();
    if (parents.hasNext()) {
      return parents.next();
    }
  } catch (err) {
    // Fall back to Drive root below.
  }
  return DriveApp.getRootFolder();
}

function driveLogFolder_() {
  const parent = spreadsheetParentFolder_();
  const folders = parent.getFoldersByName(DRIVE_LOG_FOLDER);
  if (folders.hasNext()) {
    return folders.next();
  }
  return parent.createFolder(DRIVE_LOG_FOLDER);
}

function driveLogFileName_(payload) {
  const timestamp = String(payload.timestamp || new Date().toISOString());
  const date = timestamp.slice(0, 10).replace(/[^0-9]/g, '') || Utilities.formatDate(new Date(), 'Etc/UTC', 'yyyyMMdd');
  const machine = String(payload.machine_id || 'unknown').replace(/[^0-9A-Za-z_-]/g, '_').slice(0, 40) || 'unknown';
  const participant = String(payload.participant || 'no_participant').replace(/[^0-9A-Za-z_-]/g, '_').slice(0, 40) || 'no_participant';
  return `signai_detail_${date}_${participant}_${machine}.jsonl`;
}

function appendDriveLog_(payload) {
  const folder = driveLogFolder_();
  const fileName = driveLogFileName_(payload);
  const line = JSON.stringify(payload) + '\n';
  const files = folder.getFilesByName(fileName);
  if (files.hasNext()) {
    const file = files.next();
    file.setContent(file.getBlob().getDataAsString() + line);
    return { ok: true, file_name: fileName, file_id: file.getId() };
  }
  const file = folder.createFile(fileName, line, MimeType.PLAIN_TEXT);
  return { ok: true, file_name: fileName, file_id: file.getId() };
}

function buildSummary_() {
  const events = sheet_(SHEET_EVENTS);
  ensureHeaders_(events, HEADERS);
  const rows = events.getDataRange().getValues();
  const labelIndex = HEADERS.indexOf('label');
  const statusIndex = HEADERS.indexOf('status');
  const eventIndex = HEADERS.indexOf('event');
  const participantIndex = HEADERS.indexOf('participant');
  const counts = {};
  const participantCounts = {};
  const subjectLabelCounts = {};
  let totalSaved = 0;

  for (let i = 1; i < rows.length; i += 1) {
    const row = rows[i];
    const label = String(row[labelIndex] || '').trim();
    const participant = String(row[participantIndex] || '').trim();
    const status = String(row[statusIndex] || '').trim();
    const event = String(row[eventIndex] || '').trim();
    if (!label || status !== 'saved' || event !== 'session_saved') {
      continue;
    }
    counts[label] = (counts[label] || 0) + 1;
    if (participant) {
      participantCounts[participant] = (participantCounts[participant] || 0) + 1;
      const subjectLabelKey = participant + '|' + label;
      subjectLabelCounts[subjectLabelKey] = (subjectLabelCounts[subjectLabelKey] || 0) + 1;
    }
    totalSaved += 1;
  }

  const summary = sheet_(SHEET_SUMMARY);
  summary.clearContents();
  summary.getRange(1, 1, 1, 3).setValues([['label', 'saved_count', 'updated_at']]);
  const now = new Date();
  const rowsOut = Object.keys(counts)
    .sort()
    .map((label) => [label, counts[label], now]);
  if (rowsOut.length) {
    summary.getRange(2, 1, rowsOut.length, 3).setValues(rowsOut);
  }
  summary.setFrozenRows(1);

  return {
    ok: true,
    label_counts: counts,
    participant_counts: participantCounts,
    subject_label_counts: subjectLabelCounts,
    total_saved: totalSaved,
    updated_at: now.toISOString(),
  };
}

function doPost(e) {
  try {
    const payload = readJson_(e);
    checkToken_(payload.token || '');
    delete payload.token;
    if (payload.event === 'detail_log') {
      appendLogSheet_(payload);
    } else {
      appendEvent_(payload);
    }
    let driveLog = { ok: false };
    try {
      driveLog = appendDriveLog_(payload);
    } catch (err) {
      driveLog = { ok: false, error: String(err.message || err) };
    }
    return json_({ ok: true, drive_log: driveLog });
  } catch (err) {
    return json_({ ok: false, error: String(err.message || err) });
  }
}

function doGet(e) {
  try {
    const params = e && e.parameter ? e.parameter : {};
    checkToken_(params.token || '');
    if ((params.action || '') === 'summary') {
      return json_(buildSummary_());
    }
    return json_({ ok: true, message: 'SignAI progress webhook' });
  } catch (err) {
    return json_({ ok: false, error: String(err.message || err) });
  }
}
