"""Compose retained upload settlement with per-chat admission lock ownership.

Real send(), recovery owner and module lock readers; only upload/HTTP responses
are controlled. A completes while B is still pending, on both sides of admission.
"""
import pytest
from tests import test_issue9498_send_admission_per_chat as admission


@pytest.mark.parametrize("outcome", ["upload-failed", "upload-ok-offscreen", "accepted", "uncertain"])
def test_upload_settlement_keeps_other_chat_admission_owned(monkeypatch, outcome):
    recovery = admission._cut(admission.MESSAGES_JS, "const _uploadRecoveries=", "async function _recoverCompressedSend(")
    harness = admission.HARNESS.replace("__LOCK__", "__LOCK__\n" + recovery)
    harness = harness.replace("async function uploadPendingFiles(opts){ return []; }", r"""
const originalFile = new File(['synthetic'], 'recording.webm', {type:'audio/webm'});
let releaseUpload;
const uploadGate = new Promise(resolve => { releaseUpload=resolve; });
function t(key){ return key; }
function stopApprovalPolling(){}
function stopClarifyPolling(){}
function removeThinking(){}
async function uploadPendingFiles(opts){
  if(!opts.recoveryItems) return [];
  const ok=await uploadGate;
  if(ok) for(const item of opts.recoveryItems) item.uploaded={name:item.file.name,path:'fixture/recording.webm'};
  return opts.recoveryItems.map(item=>item.uploaded).filter(Boolean);
}
""")
    monkeypatch.setattr(admission, "HARNESS", harness)
    started = outcome in ("accepted", "uncertain")
    steps = """
  type('A recording'); S.pendingFiles=[originalFile];
  const pA=send(); await flush();
"""
    if started:
        steps += "releaseUpload(true); await flush();\n"
    steps += """
  switchTo('B', 'B text'); S.pendingFiles=[];
  const pB=send(); await flush();
"""
    if outcome == "accepted":
        steps += "resolveStart('A');\n"
    elif outcome == "uncertain":
        steps += "pendingStarts.splice(pendingStarts.findIndex(p=>p.sid==='A'),1)[0].reject(new Error('response lost'));\n"
    else:
        steps += "releaseUpload(" + ("true" if outcome == "upload-ok-offscreen" else "false") + ");\n"
    steps += """
  await pA; await flush();
  out.afterA={A:keepsRow('A'), B:keepsRow('B')};
  out.recovery=[..._uploadRecoveries.values()].map(r=>({sid:r.sid,state:r.state,sameFile:r.items[0].file===originalFile}));
  out.streamA=INFLIGHT.A&&{streamId:INFLIGHT.A.streamId,reattach:INFLIGHT.A.reattach};
  type('second in B'); await send(); await flush();
  resolveStart('B'); await pB;
"""
    result = admission._run(steps)
    assert result["out"]["afterA"] == {"A": False, "B": True}
    assert [args[0] for args in admission._named(result, "api.start")] == (["A", "B"] if started else ["B"])
    assert admission._named(result, "queueSessionMessage") == [["B", "second in B"]]
    assert admission._named(result, "attachLiveStream") == [["B", "stream-B"]]
    if outcome == "accepted":
        assert result["out"]["recovery"] == []
        assert result["out"]["streamA"] == {"streamId": "stream-A", "reattach": True}
    else:
        assert result["out"]["recovery"] == [{"sid": "A", "state": "uncertain" if started else "failed", "sameFile": True}]
    admission._assert_lock_released(result)
