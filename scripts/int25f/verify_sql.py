"""Read-only PostgreSQL and QA media verification; no credentials or user text in output."""
import collections
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path

from qa_docker import compose_command, postgres_command

root = Path.cwd()
docker = compose_command()
psql = postgres_command()

def load(path):
    return json.loads((root / path).read_text(encoding="utf-8-sig"))

def execute(command, code):
    proc = subprocess.run(command, cwd=root, input=code, capture_output=True, text=True, timeout=40, check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr)
    return json.loads(proc.stdout)

data_sql = """
BEGIN READ ONLY;
WITH idem AS (
  SELECT route_key, response_json::jsonb AS payload FROM idempotency_records
), rows AS (
  SELECT s.id AS submission_id, s.skill, s.task, s.prompt_id, s.visual_asset_id,
    a.id AS assessment_id, (s.user_id=a.user_id AND s.user_id=j.user_id) AS owner_matches,
    a.is_materialized, a.quality, a.overall_estimate, j.id AS job_id, j.state, j.attempt_count,
    CASE WHEN s.skill='speaking' THEN (SELECT jsonb_agg(
      jsonb_build_object('part', z->>'part', 'audio_id', z->>'audio_artifact_id',
        'owner_matches', audio.user_id=s.user_id, 'part_matches', audio.part=z->>'part')
      ORDER BY i) FROM jsonb_array_elements(s.speaking_parts_json::jsonb) WITH ORDINALITY AS p(z,i)
      LEFT JOIN speaking_audio_artifacts audio ON audio.id=z->>'audio_artifact_id') END AS parts,
    (SELECT jsonb_object_agg(code, band) FROM assessment_criteria WHERE assessment_id=a.id) AS bands,
    a.visual_grounding_json::jsonb AS visual_grounding,
    a.visual_source_evidence_json::jsonb->>'source_sha256' AS visual_proof_sha,
    a.visual_source_evidence_json::jsonb->>'method' AS visual_proof_method,
    (SELECT count(*) FROM outbox_events WHERE job_id=j.id) AS outbox_count,
    (SELECT count(*) FROM outbox_events WHERE job_id=j.id AND dispatched_at IS NOT NULL) AS outbox_dispatched,
    (SELECT count(*) FROM quota_reservations WHERE job_id=j.id) AS reservations,
    (SELECT count(*) FROM idem WHERE route_key LIKE '%/submissions' AND payload->>'submission_id'=s.id) AS idem_submission,
    (SELECT count(*) FROM idem WHERE route_key='POST:/api/v2/assessments' AND payload->>'submission_id'=s.id) AS idem_assessment
  FROM submissions s LEFT JOIN assessments a ON a.submission_id=s.id
  LEFT JOIN assessment_jobs j ON j.assessment_id=a.id
), media AS (
  SELECT 'audio' AS kind, id, object_key, sha256, byte_length, part, user_id FROM speaking_audio_artifacts
  UNION ALL SELECT 'visual', id, object_key, sha256, byte_length, NULL, user_id FROM writing_visual_assets
), composite AS (
 SELECT c.id, c.module, c.task1_assessment_id, c.task2_assessment_id, c.task1_band, c.task2_band,
 c.writing_band_estimate, c.quality, s1.prompt_id,
 (s1.user_id=c.user_id AND s2.user_id=c.user_id AND s1.task='task1' AND s2.task='task2'
   AND s1.module=c.module AND s2.module=c.module AND s1.id<>s2.id
   AND a1.overall_estimate=c.task1_band AND a2.overall_estimate=c.task2_band) AS linkage,
 (SELECT COUNT(*) FROM idem WHERE payload->>'composite_id'=c.id) AS idempotency
 FROM writing_composites c JOIN assessments a1 ON c.task1_assessment_id=a1.id
 JOIN assessments a2 ON c.task2_assessment_id=a2.id
 JOIN submissions s1 ON a1.submission_id=s1.id JOIN submissions s2 ON a2.submission_id=s2.id
)
SELECT jsonb_build_object(
  'postgres', current_setting('server_version'),
  'alembic', (SELECT json_agg(version_num ORDER BY version_num) FROM alembic_version),
  'submissions', (SELECT jsonb_agg(to_jsonb(rows) ORDER BY submission_id, assessment_id) FROM rows),
  'media', (SELECT jsonb_agg(to_jsonb(media)-'user_id' ||
     jsonb_build_object('idem', (SELECT count(*) FROM idem WHERE coalesce(payload->>'audio_artifact_id',payload->>'visual_asset_id')=media.id)) ORDER BY id) FROM media),
  'composites', (SELECT jsonb_agg(to_jsonb(composite) ORDER BY id) FROM composite),
  'questions', (SELECT jsonb_agg(id ORDER BY id) FROM user_questions),
  'counts', jsonb_build_object('submissions',(SELECT count(*) FROM submissions),
    'assessments',(SELECT count(*) FROM assessments), 'jobs',(SELECT count(*) FROM assessment_jobs),
    'outbox',(SELECT count(*) FROM outbox_events), 'audio',(SELECT count(*) FROM speaking_audio_artifacts),
    'visual',(SELECT count(*) FROM writing_visual_assets), 'composite',(SELECT count(*) FROM writing_composites),
    'quota_reservation',(SELECT count(*) FROM quota_reservations), 'usage_event',(SELECT count(*) FROM usage_events),
    'question',(SELECT count(*) FROM user_questions),
    'invites_used_A_B',(SELECT count(*) FROM invitations WHERE redeemed_at IS NOT NULL AND assigned_email IN ('learner1@example.invalid','learner2@example.invalid')))
);
COMMIT;
"""
media_code = """import hashlib,json,sys
from pathlib import Path
items=json.loads(sys.stdin.readline())
result=[]
for item in items:
    path=(Path('/media')/item['kind']/item['object_key']).resolve()
    assert path.is_relative_to('/media')
    payload=path.read_bytes()
    result.append({'id':item['id'],'size':len(payload),'sha256':hashlib.sha256(payload).hexdigest()})
print(json.dumps(result))
"""
artifact_ids = {}
cases = []
for group in ("18", "Quota", "Composite"):
    for case in load(f"browser-{group}/real-browser-results.json"):
        cases.append((group,case))
ticket = load("runtime-enqueue.json")["ticket"]
cases.append(("Worker", {"name":"qa-worker-recovery","status":"PASS","result":ticket,"requests":[]}))
for path in ("runtime-ocrnegative.json", "runtime-checkbrokenocr.json"):
    for case in load(path)["ocrCases"]:
        cases.append(("OCR", {"name":case["name"],"status":"PASS","result":case,"requests":[]}))
for _,case in cases:
    sid = set()
    aids = collections.defaultdict(set)
    for row in (case.get("result") or {}, *case.get("requests", []), *case.get("captures",[])):
        for key,val in row.items():
            if not isinstance(val,str):
                continue
            known = re.search(r"submission_?id$",key,re.I) or key in ("audio_artifact_id","visual_asset_id","composite_id","compositeId","questionId","artifactId")
            if not known:
                continue
            try:
                uuid.UUID(val)
            except ValueError:
                continue
            if re.search(r"submission_?id$",key,re.I):
                sid.add(val)
            else:
                aids[key].add(val)
    artifact_ids[case["name"]] = (sid,dict(aids))

data = execute(psql,data_sql)
media_input = [{"id":m["id"],"kind":m["kind"],"object_key":m.pop("object_key")} for m in data["media"]]
# Pass JSON and code through separate input channels, with path data never written as an artifact.
media_values = execute([*docker, "exec", "-T", "api", "python", "-c", media_code],json.dumps(media_input)+"\n")
by_hash = {m["id"]:m for m in media_values}
for entry in data["media"]:
    actual = by_hash[entry["id"]]
    entry["blob_sha_match"] = actual["sha256"] == entry["sha256"]
    entry["blob_size_match"] = actual["size"] == entry["byte_length"]

expected = [1,1,1,1,2,1,0,2,2,1,1,1,1,1,1,1,0,0,1,2,1]
expected.extend(1 for group, _ in cases if group == "OCR")
all_ids=set()
rows=collections.defaultdict(list)
for row in data["submissions"]:
    rows[row["submission_id"]].append(row)
by_artifact={m["id"]:m for m in data["media"]}
by_composite={m["id"]:m for m in data["composites"]}
checks = []
failures=[]
for (group,case),count in zip(cases,expected,strict=True):
    c=case["name"]
    ids, attachments=artifact_ids[c]
    all_ids.update(ids)
    selected=[x for sid in sorted(ids) for x in rows[sid]]
    valid=(len(ids)==len(selected)==count)
    for x in selected:
        valid &= (x["state"]=="succeeded" and x["attempt_count"]==1 and
            x["owner_matches"] and x["is_materialized"] and x["outbox_count"]==1 and
            x["outbox_dispatched"]==1 and x["reservations"]==0 and
            x["idem_submission"]==x["idem_assessment"]==1)
        if x["parts"]:
            names=[part["part"] for part in x["parts"]]
            valid &= all(part["owner_matches"] and part["part_matches"] for part in x["parts"])
            valid &= len(names)==1 or names==["part1","part2","part3"]
            valid &= x["overall_estimate"] is None and x["bands"].get("P") is None
        if c == "real-custom-writing-grounded-visual":
            expected_sha = case["result"]["fixtureSha256"]
            valid &= x["overall_estimate"] is not None and x["bands"].get("TA") is not None
            valid &= x["visual_grounding"]["grounding_status"] == "grounded"
            valid &= x["visual_grounding"]["verified_facts_count"] > 0
            valid &= x["visual_proof_sha"] == expected_sha == by_artifact[x["visual_asset_id"]]["sha256"]
            valid &= x["visual_proof_method"] == "tesseract_eng_pixel_geometry_v1"
        elif group == "OCR":
            valid &= x["overall_estimate"] is None and x["bands"].get("TA") is None
            valid &= x["visual_grounding"]["verified_facts_count"] == 0 and x["visual_proof_sha"] is None
        if x["visual_asset_id"]:
            valid &= x["visual_asset_id"] in by_artifact
    for key, values in attachments.items():
        if key in ("composite_id","compositeId"):
            valid &= all(v in by_composite and by_composite[v]["linkage"] and by_composite[v]["idempotency"]==1 for v in values)
        elif key in ("audio_artifact_id","visual_asset_id","artifactId"):
            valid &= all(v in by_artifact and by_artifact[v]["idem"]==1 for v in values)
        elif key=="questionId":
            valid &= all(v in data["questions"] for v in values)
    if not valid:
        failures.append(c)
    checks.append({"group":group,"case":c,"browser_status":case["status"],
        "sql_status":"PASS" if valid else "FAIL","expected_submissions":count,"actual_rows":len(selected),
        "linked_resources":{key:sorted(value) for key,value in attachments.items()},"rows":selected})

if all_ids != set(rows):
    failures.append("all-submission-id-reconciliation")
if not all(m["idem"]==1 and m["blob_sha_match"] and m["blob_size_match"] for m in data["media"]):
    failures.append("media-blob-or-idempotency")
if data["counts"]["outbox"] != len(all_ids) or data["counts"]["quota_reservation"] or data["counts"]["usage_event"]:
    failures.append("outbox-or-quota-total")
data.pop("submissions")
data["cases"]=checks
data["failures"]=failures
data["status"]="FAIL" if failures else "PASS"
data["fixture"]="synthetic_input; not an accuracy measurement"
(root / ("sql-"+sys.argv[1]+".json")).write_text(json.dumps(data,indent=2),encoding="utf-8")
print(data["status"], data["counts"], failures)
sys.exit(bool(failures))
