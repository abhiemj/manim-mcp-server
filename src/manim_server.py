import subprocess
import os
import shutil
import uuid
import threading
import time
import glob
from mcp.server.fastmcp import FastMCP

mcp = FastMCP()

MANIM_EXECUTABLE = os.getenv("MANIM_EXECUTABLE", "manim")
BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media")
os.makedirs(BASE_DIR, exist_ok=True)

JOBS = {}
JOBS_LOCK = threading.Lock()


def _run_job(job_id: str, manim_code: str, tmpdir: str, auto_play: bool):
    script_path = os.path.join(tmpdir, "scene.py")
    try:
        with open(script_path, "w") as f:
            f.write(manim_code)

        # -p opens the video in the default player when done. Runs in this
        # thread only, so it blocks just this job's status, not the server.
        flags = ["-ql", "-p"] if auto_play else ["-ql"]

        result = subprocess.run(
            [MANIM_EXECUTABLE, *flags, script_path],
            capture_output=True, text=True, cwd=tmpdir, timeout=600,
        )

        video_path = None
        if result.returncode == 0:
            matches = glob.glob(os.path.join(tmpdir, "media", "videos", "**", "*.mp4"), recursive=True)
            if matches:
                video_path = max(matches, key=os.path.getmtime)

        with JOBS_LOCK:
            JOBS[job_id].update(
                status="success" if result.returncode == 0 else "failed",
                returncode=result.returncode,
                stdout=result.stdout[-4000:],
                stderr=result.stderr[-4000:],
                finished_at=time.time(),
                video_path=video_path,
            )
    except subprocess.TimeoutExpired:
        with JOBS_LOCK:
            JOBS[job_id].update(status="timeout", stderr="Exceeded 10 min timeout.", finished_at=time.time())
    except Exception as e:
        with JOBS_LOCK:
            JOBS[job_id].update(status="error", stderr=str(e), finished_at=time.time())


@mcp.tool()
def execute_manim_code(manim_code: str, auto_play: bool = True) -> str:
    """Render Manim code on the user's machine. Async — returns a job_id
    immediately, use check_manim_job to poll. No LaTeX installed: use
    Text(), not MathTex()/Tex().

    auto_play (default True): opens the finished video in the default
    player automatically. While that player window is open, the job stays
    in status "running" — this is expected, not a stall. Set False for a
    quick success/fail result with no popup (e.g. before copying the file
    elsewhere)."""
    job_id = uuid.uuid4().hex[:8]
    tmpdir = os.path.join(BASE_DIR, f"manim_tmp_{job_id}")
    os.makedirs(tmpdir, exist_ok=True)

    with JOBS_LOCK:
        JOBS[job_id] = dict(
            status="running", tmpdir=tmpdir, stdout="", stderr="",
            returncode=None, started_at=time.time(), finished_at=None,
            auto_play=auto_play,
        )

    threading.Thread(target=_run_job, args=(job_id, manim_code, tmpdir, auto_play), daemon=True).start()

    return (
        f"Job started. job_id={job_id}\n"
        f"Output directory: {tmpdir}\n"
        f"Call check_manim_job('{job_id}') to poll."
    )


@mcp.tool()
def check_manim_job(job_id: str) -> str:
    """Poll a render job's status. "running" with auto_play=True can mean
    the render is done and a video player is open waiting to be closed, not
    that it's still rendering. "success" includes VIDEO_FILE, the path to
    the .mp4."""
    with JOBS_LOCK:
        job = JOBS.get(job_id)

    if job is None:
        return f"No job found with id: {job_id}"

    if job["status"] == "running":
        elapsed = time.time() - job["started_at"]
        if job.get("auto_play"):
            return f"Job {job_id} running ({elapsed:.0f}s). May be waiting on the video player to be closed."
        return f"Job {job_id} running ({elapsed:.0f}s)."

    if job["status"] == "success":
        if job.get("video_path"):
            return f"Job {job_id} succeeded.\nVIDEO_FILE: {job['video_path']}"
        return f"Job {job_id} succeeded, no .mp4 found. Check: {job['tmpdir']}"

    return f"Job {job_id} status: {job['status']}\nstderr (tail):\n{job['stderr']}"


@mcp.tool()
def cleanup_manim_temp_dir(directory: str) -> str:
    """Delete a job's temp output directory. Irreversible — call only after
    any needed files have been copied out."""
    try:
        if os.path.exists(directory):
            shutil.rmtree(directory)
            return f"Cleanup successful for directory: {directory}"
        return f"Directory not found: {directory}"
    except Exception as e:
        return f"Failed to clean up directory: {directory}. Error: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")