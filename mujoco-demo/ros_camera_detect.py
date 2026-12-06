"""Subscribe to MuJoCo ROS 2 cameras and run a person detector on recent frames.

This records detections for CV integration. With ``--backend-url`` it also keeps the backend's
Sensor heartbeats and Worker snapshot fresh (see ``perception_feed``), and with
``--hazard-zone-id`` opens a CRITICAL WORKER_INTRUSION HazardEvent when any fixed CCTV sees a
worker inside that KEEP_OUT Zone (see ``hazard_reporter``). It never resolves events or commands
the robot directly.
Florence-2 <OD> has no confidence score; RT-DETR scores are checked against the WORKER
threshold, and every returned label is recorded for miss analysis. With several
``--topic`` options one detector serves the cameras in turn, newest frame per camera, or all
cameras in one model call with ``--batch-cameras``.
"""

import argparse
from collections import OrderedDict
import json
import math
import os
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from pathlib import Path

import rclpy
import torch
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from geometry_msgs.msg import PoseArray
from sensor_msgs.msg import CameraInfo, Image as RosImage

from amr_ground_view import ground_observations

from camera_frames import (LatestFrameBuffer, frame_file_name, person_detections, rgb_image,
                           take_round_robin)
from detectors import DETECTORS, WORKER_SCORE_THRESHOLD
from florence_detect import percentile
from camera_calib import frame_matches, load_calibration, normalize_camera, scene_calibration
from hazard_reporter import (BackendClient, IntrusionTracker, build_hazard, keep_out_ring,
                             new_run_id, observation_id, workers_in_zone)
from perception_feed import (FEED_INTERVAL_SECONDS, SEND_MAX_RETRIES, LatestSender, WorkerFusion,
                             parse_utc, sensor_payload, utc_now)


DEFAULT_TOPIC = "/cctv_1/image_raw"
DEFAULT_MODELS = {"florence2": "microsoft/Florence-2-base", "rtdetr": "PekingU/rtdetr_r50vd"}
DEFAULT_SCENE = Path(__file__).resolve().parents[1] / "control/mujoco/models/scenario_scene.xml"



def serve_preview(path, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?", 1)[0] != "/preview.jpg":
                return self.send_error(404)
            try:
                with path.open("rb") as file:
                    if time.time() - os.fstat(file.fileno()).st_mtime > 3.0:
                        return self.send_error(503, "Detection preview is stale")
                    body = file.read()
            except FileNotFoundError:
                return self.send_error(503, "Detection preview is warming up")
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def fixed_cameras(topics, calibration_path=None, scene_path=DEFAULT_SCENE):
    """Calibration per topic, from ``--camera-calib`` or else the MuJoCo scene's fixed CCTVs.

    Without a file, ``/cctv_1/image_raw`` maps to the scene camera ``cctv_1`` at 640x480.
    """
    try:
        if calibration_path is not None:
            cameras = load_calibration(calibration_path)
        else:
            sensor_ids = [topic.strip("/").split("/")[0] for topic in topics]
            entries = scene_calibration(scene_path, sensor_ids, 640, 480)["cameras"]
            cameras = {camera["topic"]: camera for camera in map(normalize_camera, entries)}
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"Camera calibration error: {exc}") from exc
    missing = [topic for topic in topics if topic not in cameras]
    if missing:
        raise SystemExit(f"No calibration for {', '.join(missing)}")
    return {topic: cameras[topic] for topic in topics}


def write_detection_preview(path, image, record):
    """실제로 검출한 원본 프레임 위에 같은 프레임의 검출 상자를 표시한다."""
    from PIL import ImageDraw

    preview = image.copy()
    draw = ImageDraw.Draw(preview)
    stamp = record["stamp"]
    sim_time = stamp["sec"] + stamp["nanosec"] / 1e9
    camera_label = record["sensor_id"].upper().replace("_", " ")
    fused = record.get("preview_fusion")
    if fused is not None:
        nearest = fused["nearest_m"]
        detail = f"{fused['count']} tracked | nearest ~{nearest:.2f} m" if nearest is not None else "No ranged observation"
        draw.rectangle((8, 32, 266, 52), fill="#10252c")
        draw.text((14, 36), detail, fill="white")
    draw.rectangle((8, 8, 184, 29), fill="#10252c")
    draw.text((14, 12), f"{camera_label}  T+{sim_time:07.2f}s", fill="white")
    danger = (record.get("hazard") or {}).get("in_keep_out", False)
    color = "#ff674d" if danger else "#63e7b5"
    for person in record["people"]:
        x, y, _, _ = person["bbox_xyxy"]
        draw.rectangle(person["bbox_xyxy"], outline=color, width=3)
        confidence = person["confidence"]
        label = "WORKER" if confidence is None else f"WORKER {confidence:.0%}"
        if (distance := person.get("estimated_distance_m")) is not None:
            label += f" ~{distance:.2f} m"
        draw.text((x + 3, max(54 if fused is not None else 31, y - 15)), label, fill=color, stroke_width=2, stroke_fill="#10252c")
    temp = path.with_suffix(".tmp")
    preview.save(temp, format="JPEG", quality=85)
    temp.replace(path)
    if hazard_id := (record.get("hazard") or {}).get("hazard_id"):
        path.with_name(f"{hazard_id}.jpg").write_bytes(path.read_bytes())


class TopicStats:
    def __init__(self, topic):
        self.topic = topic
        self.frames = LatestFrameBuffer()
        self.processed = 0
        self.stale = 0
        self.invalid = 0
        self.calibration_mismatch = 0
        self.processing_ms = []
        self.queue_age_ms = []

    def summary(self, now):
        counters = self.frames.snapshot()
        first = counters.pop("first_received_monotonic")
        counters.pop("last_received_monotonic")
        elapsed = 0.0 if first is None else now - first
        return {
            "processed": self.processed, **counters, "stale_pending": self.stale,
            "invalid_frames": self.invalid, "calibration_mismatch_frames": self.calibration_mismatch,
            "local_window_seconds": elapsed,
            "local_processing_hz": self.processed / elapsed if elapsed > 0 else 0.0,
            "p95_processing_ms": percentile(self.processing_ms, 0.95) if self.processing_ms else None,
            "p95_queue_age_ms": percentile(self.queue_age_ms, 0.95) if self.queue_age_ms else None,
        }


class CameraDetector(Node):
    def __init__(self, detector, args):
        super().__init__("cv_camera_detector" if args.preview_port is None else f"cv_preview_{args.preview_port}")
        self.detector = detector
        self.args = args
        self.output = args.output
        self.topics = [TopicStats(topic) for topic in args.topic]
        self.next_index = 0
        self.processed = 0
        self.saved_misses = 0
        self.finished = False
        self.stop_reason = "interrupted"
        self.started = time.monotonic()
        # 시뮬레이션 시각은 실행마다 0부터 다시 시작하므로 실행 ID로 관측 ID가 겹치지 않게 한다.
        self.run_id = new_run_id()
        self.processing_ms = []
        self.queue_age_ms = []
        self.backend = getattr(args, "backend", None)
        self.hazard = getattr(args, "hazard", None)
        self.hazard_sensors = {
            sensor_id for sensor_id, zone_ids in self.backend["coverage"].items()
            if self.hazard is not None and self.hazard["zone_id"] in zone_ids
        } if self.backend is not None else set()
        self.tracker = IntrusionTracker(sorted(self.hazard_sensors))
        self.hazard_ids = []
        self.hazard_failures = 0
        self.file = self.output.open("w", encoding="utf-8")
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        # Separate callback groups and two executor threads let reception continue
        # during slow inference. The default group serializes inference callbacks.
        self.receive_group = MutuallyExclusiveCallbackGroup()
        for stats in self.topics:
            self.create_subscription(RosImage, stats.topic, stats.frames.put, qos,
                                     callback_group=self.receive_group)
        self.preview_fusion = WorkerFusion([]) if getattr(args, "amr_fusion_preview", False) else None
        self.frame_poses = OrderedDict()
        self.amr_intrinsics = None
        if self.preview_fusion is not None:
            self.create_subscription(PoseArray, "/amr_camera/frame_poses", self._receive_amr_pose, qos,
                                     callback_group=self.receive_group)
            self.create_subscription(CameraInfo, "/amr_camera/camera_info", self._receive_amr_info, qos,
                                     callback_group=self.receive_group)
        self.create_timer(0.01, self._process_latest)
        if self.backend is not None:
            keep_out = [z["zone_id"] for z in self.backend["zones"] if z.get("zone_type") == "KEEP_OUT"]
            self.fusion = WorkerFusion(self.backend["zones"], keep_out)
            self.sender = LatestSender(self._send_feed, self._feed_error)
            self.create_timer(FEED_INTERVAL_SECONDS, self._publish_feed,
                              callback_group=MutuallyExclusiveCallbackGroup())
        self.get_logger().info(
            f"Listening on {', '.join(args.topic)}; writing detections to {self.output}; run_id={self.run_id}")

    def _check_stop(self, now):
        snapshots = [stats.frames.snapshot() for stats in self.topics]
        for stats, counters in zip(self.topics, snapshots):
            last = counters["last_received_monotonic"]
            if now - (last if last is not None else self.started) >= self.args.idle_timeout_seconds:
                self.stop_reason, self.finished = "input_timeout", True
                self.get_logger().error(
                    f"Camera input timed out on {stats.topic}; check the publisher and ROS graph")
                return True
        firsts = [c["first_received_monotonic"] for c in snapshots
                  if c["first_received_monotonic"] is not None]
        if (self.args.duration_seconds is not None and firsts
                and now - min(firsts) >= self.args.duration_seconds):
            self.stop_reason, self.finished = "duration_reached", True
            return True
        return False

    def _save_miss(self, image, sensor_id, stamp):
        if self.args.save_misses_dir is None or self.saved_misses >= self.args.max_saved_misses:
            return None
        path = self.args.save_misses_dir / frame_file_name(sensor_id, stamp.sec, stamp.nanosec)
        image.save(path)
        self.saved_misses += 1
        return str(path)

    def _send_feed(self, kind, payload):
        client = self.backend["client"]
        if kind == "workers":
            client.put_worker_snapshot(payload)
        else:
            client.put_sensor(payload)

    def _feed_error(self, key, exc):
        self.get_logger().warning(f"Backend feed {key} failed: {exc}")

    def _sensor_payloads(self, offline=False):
        now = utc_now()
        frames_by_topic = {stats.topic: stats.frames.snapshot() for stats in self.topics}
        for topic, camera in self.backend["cameras"].items():
            sensor_id = topic.strip("/").split("/")[0]
            received_at = frames_by_topic[topic]["last_received_at_utc"]
            last_frame_at = None if received_at is None else parse_utc(received_at)
            yield sensor_id, sensor_payload(sensor_id, topic, camera, self.backend["coverage"][sensor_id],
                                            last_frame_at, now, offline)

    def _publish_feed(self):
        """Sensor heartbeats every tick (DEGRADED once a camera stalls) and a Worker snapshot when newer."""
        for sensor_id, payload in self._sensor_payloads():
            self.sender.submit(f"sensor:{sensor_id}", "sensor", payload)
        self._publish_worker_snapshot()

    def _publish_worker_snapshot(self):
        snapshot = self.fusion.snapshot(utc_now())
        if snapshot is not None:
            self.sender.submit("workers", "workers", snapshot)

    def _report_hazard(self, topic, sensor_id, stamp, received_at, people, width, height):
        """Project people to the floor, track KEEP_OUT entries and open a HazardEvent once per entry."""
        camera = self.backend["cameras"][topic]
        positions, in_zone = workers_in_zone(people, width, height, camera, self.hazard["ring"])
        ids = [observation_id(self.run_id, sensor_id, stamp.sec, stamp.nanosec, index)
               for index, point in enumerate(positions) if point["in_zone"]]
        # ROS 헤더는 시뮬레이션 경과 시각일 수 있다. Backend의 최신성 검사는
        # Sensor·Worker 스냅샷과 같은 프레임 수신 UTC 시각을 사용한다.
        trigger = self.tracker.update(
            sensor_id,
            in_zone,
            time.monotonic(),
            ids,
            detected_at=received_at,
        )
        # observation_ids는 이 기록(run_id, sensor_id, stamp)과 같은 키로 만들어 HazardEvent에서 JSONL로 추적된다.
        result = {"ground_positions": positions, "in_keep_out": in_zone, "observation_ids": ids,
                  "hazard_id": None}
        clearance = self.tracker.clearance()
        if clearance is not None:
            try:
                self.hazard["client"].post_clearance(clearance)
            except Exception as exc:
                self.hazard_failures += 1
                self.get_logger().error(f"Hazard clearance POST failed: {exc}")
            else:
                self.tracker.mark_clearance_reported()
                result["clearance_hazard_id"] = clearance["hazard_id"]
                self.get_logger().info(
                    f"CV clearance acknowledged for {clearance['hazard_id']}"
                )
        if trigger is None:
            return result
        hazard = build_hazard(self.hazard["zone_id"], self.hazard["robot_ids"], trigger)
        try:
            created = self.hazard["client"].post_hazard(hazard)
        except Exception as exc:  # 다음 프레임에서 다시 보낸다
            self.hazard_failures += 1
            self.get_logger().error(f"HazardEvent POST failed: {exc}")
            return result
        self.tracker.mark_reported()
        self.hazard_ids.append(created["hazard_id"])
        result["hazard_id"] = created["hazard_id"]
        self.get_logger().warning(
            f"CRITICAL WORKER_INTRUSION {created['hazard_id']} in {self.hazard['zone_id']} by {sensor_id}")
        return result

    def _receive_amr_info(self, info):
        if info.header.frame_id == "camera_amr_camera" and all(v == 0 for v in info.d):
            self.amr_intrinsics = (info.width, info.height,
                                   dict(zip(("fx", "fy", "cx", "cy"), (info.k[0], info.k[4], info.k[2], info.k[5]))))

    def _receive_amr_pose(self, message):
        if message.header.frame_id != "world" or len(message.poses) != 2:
            return
        stamp = message.header.stamp
        self.frame_poses[(stamp.sec, stamp.nanosec)] = message.poses
        if len(self.frame_poses) > 120:
            self.frame_poses.popitem(last=False)

    def _preview_observations(self, stats, frame, people):
        msg = frame.message
        frame_at = parse_utc(frame.received_at_utc)
        now = utc_now()
        if not 0 <= (now - frame_at).total_seconds() < self.preview_fusion.max_age:
            return None
        if stats.topic != "/amr_camera/image_raw":
            camera = self.args.preview_cameras[stats.topic]
            if frame_matches(camera, msg.width, msg.height):
                points, _ = workers_in_zone(people, msg.width, msg.height, camera, None)
                self.preview_fusion.update(stats.topic.split("/")[1], frame_at, points)
            return None

        stamp = msg.header.stamp
        poses = self.frame_poses.get((stamp.sec, stamp.nanosec))
        intrinsics = self.amr_intrinsics
        if msg.header.frame_id != "camera_amr_camera" or not poses or not intrinsics or intrinsics[:2] != (msg.width, msg.height):
            return None
        camera, base = poses
        p, q, b = camera.position, camera.orientation, base.position
        points = ground_observations(people, msg.width, msg.height, intrinsics[2],
                                     (p.x, p.y, p.z), (q.x, q.y, q.z, q.w), (b.x, b.y, b.z))
        self.preview_fusion.update("amr_camera", frame_at, points)
        workers = (self.preview_fusion.snapshot(now, only_new=False) or {}).get("workers", [])
        distances = [math.hypot(w["pose"]["position"]["x"] - b.x, w["pose"]["position"]["y"] - b.y)
                     for w in workers]
        return {"count": len(workers), "nearest_m": min(distances, default=None), "workers": workers}

    def _take_frames(self):
        """One frame in turn, or with ``--batch-cameras`` the latest frame of every camera that has one."""
        buffers = [stats.frames for stats in self.topics]
        if not self.args.batch_cameras:
            index, frame = take_round_robin(buffers, self.next_index)
            if frame is None:
                return []
            self.next_index = (index + 1) % len(self.topics)
            return [(self.topics[index], frame)]
        return [(stats, frame) for stats, frame in ((s, s.frames.take()) for s in self.topics)
                if frame is not None]

    def _process_latest(self):
        if self.finished:
            return
        now = time.monotonic()
        if self._check_stop(now):
            return
        batch = []
        started = time.perf_counter()
        for stats, frame in self._take_frames():
            age_ms = (time.monotonic() - frame.received_monotonic) * 1000
            if age_ms > self.args.max_frame_age_ms:
                stats.stale += 1
                continue
            try:
                image = rgb_image(frame.message)
            except ValueError as error:
                self.get_logger().warning(f"Skipping camera frame from {stats.topic}: {error}")
                stats.invalid += 1
                continue
            batch.append((stats, frame, age_ms, image))
        if not batch:
            return
        detections, inference_ms = self.detector.detect_batch([item[3] for item in batch])
        people_list = [person_detections(detection, frame.message.width, frame.message.height,
                                         WORKER_SCORE_THRESHOLD)
                       for detection, (_, frame, _, _) in zip(detections, batch)]
        # 묶음 처리에서는 처리 시간이 같은 묶음의 카메라 모두에 공통이다.
        processing_ms = (time.perf_counter() - started) * 1000

        for (stats, frame, age_ms, image), detection, people in zip(batch, detections, people_list):
            msg = frame.message
            stamp = msg.header.stamp
            sensor_id = msg.header.frame_id.removeprefix("camera_")
            record = {
                "run_id": self.run_id,
                "topic": stats.topic,
                "sensor_id": sensor_id,
                "frame_id": msg.header.frame_id,
                "stamp": {"sec": stamp.sec, "nanosec": stamp.nanosec},
                "stamp_clock": "publisher_ros_clock",
                "received_at_utc": frame.received_at_utc,
                "processed_at_utc": datetime.now(timezone.utc).isoformat(),
                "queue_age_ms": age_ms,
                "image_size": [msg.width, msg.height],
                "detector": self.detector.name,
                "task": self.detector.task,
                "batch_size": len(batch),
                "people": people,
                "pending_confidence": detection.get("scores") is None and bool(people),
                # 모든 라벨을 남겨 미탐지가 '못 찾음'인지 '다른 라벨'인지 구분한다.
                "all_detections": {"labels": detection["labels"], "bboxes": detection["bboxes"],
                                   "scores": detection.get("scores")},
                "worker_score_threshold": WORKER_SCORE_THRESHOLD if detection.get("scores") is not None else None,
                "generation_ms": inference_ms,
                "processing_ms": processing_ms,
                # 작업자를 못 찾은 실제 입력 영상. 저장 시간은 processing_ms에 넣지 않는다.
                "saved_frame": None if people else self._save_miss(image, sensor_id, stamp),
                "note": "Detection record only; not an approved safety Observation or HazardEvent.",
            }
            calibration = None if self.backend is None else self.backend["cameras"][stats.topic]
            if calibration is not None and not frame_matches(calibration, msg.width, msg.height):
                # 보정과 다른 크기의 영상은 투영하지 않는다. 작업자 없음으로 보고하지 않아
                # 센서는 곧 DEGRADED가 되고 관측 공백 규칙이 실행을 막는다.
                stats.calibration_mismatch += 1
                if stats.calibration_mismatch == 1:
                    self.get_logger().error(
                        f"{stats.topic} is {msg.width}x{msg.height} but calibrated for "
                        f"{calibration['width']}x{calibration['height']}; skipping backend reports")
                calibration = None
            if calibration is not None:
                received_at = parse_utc(frame.received_at_utc)
                if stats.topic.strip("/").split("/")[0] in self.hazard_sensors:
                    record["hazard"] = self._report_hazard(
                        stats.topic, sensor_id, stamp, received_at, people, msg.width, msg.height
                    )
                positions = (record["hazard"]["ground_positions"] if "hazard" in record else
                             workers_in_zone(people, msg.width, msg.height,
                                             self.backend["cameras"][stats.topic], None)[0])
                self.fusion.update(stats.topic.strip("/").split("/")[0], received_at, positions)
                # CPU inference can consume most of the two-second backend freshness
                # budget. Submit immediately after processing rather than waiting for
                # the periodic heartbeat tick, which can make an otherwise fresh frame
                # stale before its Worker snapshot leaves the process.
                self._publish_worker_snapshot()
            if self.preview_fusion is not None:
                record["preview_fusion"] = self._preview_observations(stats, frame, people)
            if self.args.preview_jpeg is not None and stats.topic == self.args.preview_topic:
                write_detection_preview(self.args.preview_jpeg, image, record)
            self.file.write(json.dumps(record, ensure_ascii=False) + "\n")
            for target in (stats, self):
                target.processing_ms.append(processing_ms)
                target.queue_age_ms.append(age_ms)
                target.processed += 1
            if self.processed == 1 or self.processed % 30 == 0:
                received = sum(s.frames.snapshot()["received_callbacks"] for s in self.topics)
                self.get_logger().info(
                    f"processed={self.processed} received={received} people={len(people)} topic={stats.topic}")
        self.file.flush()
        if self.args.max_frames is not None and self.processed >= self.args.max_frames:
            self.stop_reason, self.finished = "max_frames_reached", True

    def close(self):
        self.file.close()
        if self.backend is not None:
            # 종료하면 이 카메라로는 더 관측하지 않으므로 OFFLINE으로 알린다.
            for sensor_id, payload in self._sensor_payloads(offline=True):
                self.sender.submit(f"sensor:{sensor_id}", "sensor", payload)
            # 남은 요청(카메라별 Sensor + 작업자 스냅샷)이 각자 HTTP 시간 제한까지 걸려도 기다린다.
            requests = len(self.backend["cameras"]) + 1
            self.sender.close(timeout=self.backend["client"].timeout * requests * (1 + SEND_MAX_RETRIES))
        now = time.monotonic()
        per_topic = {stats.topic: stats.summary(now) for stats in self.topics}
        firsts = [s.frames.snapshot()["first_received_monotonic"] for s in self.topics]
        firsts = [value for value in firsts if value is not None]
        elapsed = now - min(firsts) if firsts else 0.0
        summary = {
            "run_id": self.run_id,
            "topics": [stats.topic for stats in self.topics], "detector": self.detector.name,
            "model": self.args.model, "device": self.args.device,
            "gpu": torch.cuda.get_device_name(0) if self.args.device == "cuda" else None,
            "stop_reason": self.stop_reason, "processed": self.processed,
            "received_callbacks": sum(t["received_callbacks"] for t in per_topic.values()),
            "replaced_pending": sum(t["replaced_pending"] for t in per_topic.values()),
            "stale_pending": sum(t["stale_pending"] for t in per_topic.values()),
            "invalid_frames": sum(t["invalid_frames"] for t in per_topic.values()),
            "local_window_seconds": elapsed,
            "local_processing_hz": self.processed / elapsed if elapsed > 0 else 0.0,
            "p95_processing_ms": percentile(self.processing_ms, 0.95) if self.processing_ms else None,
            "p95_queue_age_ms": percentile(self.queue_age_ms, 0.95) if self.queue_age_ms else None,
            "batch_cameras": self.args.batch_cameras, "num_beams": self.args.num_beams,
            "per_topic": per_topic,
            "saved_misses": self.saved_misses,
            "hazard_ids": self.hazard_ids, "hazard_post_failures": self.hazard_failures,
            "backend_feed_sent": self.sender.sent if self.backend is not None else 0,
            "backend_feed_failures": self.sender.failures if self.backend is not None else 0,
            "measurement_note": (
                "Local window starts at the first received callback on any topic; includes cold inference "
                "and result writes. Per-topic rates share one detector. Queue age uses local monotonic time "
                "since receipt; not capture/network/end-to-end latency. DDS drops before callbacks are not "
                "counted. Publisher ROS stamps are preserved without assuming they share a clock with UTC. "
                "This does not validate a safety KPI."
            ),
        }
        summary_path = self.output.with_suffix(".summary.json")
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Summary saved to: {summary_path.resolve()}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", action="append",
                        help=f"camera image topic; repeat for several cameras (default {DEFAULT_TOPIC})")
    parser.add_argument("--detector", choices=sorted(DETECTORS), default="florence2")
    parser.add_argument("--device", choices=("cpu", "cuda", "mps"), default="cuda")
    parser.add_argument("--preview-jpeg", type=Path, help="atomically replace a preview of the processed frame")
    parser.add_argument("--amr-fusion-preview", action="store_true",
                        help="merge fixed CCTV and frame-aligned AMR observations for diagnostics only")
    parser.add_argument("--preview-port", type=int, help="serve the recent preview over local HTTP")
    parser.add_argument("--model", help="model id or local path (default depends on --detector)")
    parser.add_argument("--output", type=Path, default=Path("vlm_results/ros_camera.jsonl"))
    stop = parser.add_mutually_exclusive_group()
    stop.add_argument("--max-frames", type=int)
    stop.add_argument("--duration-seconds", type=float)
    parser.add_argument("--idle-timeout-seconds", type=float, default=15)
    parser.add_argument("--max-frame-age-ms", type=float, default=500)
    parser.add_argument("--save-misses-dir", type=Path,
                        help="save input frames with no WORKER detection as PNG for miss analysis")
    parser.add_argument("--max-saved-misses", type=int, default=300)
    parser.add_argument("--preview-topic", help="camera topic to show in --preview-jpeg")
    parser.add_argument("--batch-cameras", action="store_true",
                        help="run the latest frame of every camera in one model call")
    parser.add_argument("--num-beams", type=int, default=3, help="Florence-2 beam search width")
    parser.add_argument("--backend-url",
                        help="send Sensor heartbeats and Worker snapshots to this backend (e.g. http://127.0.0.1:8000)")
    parser.add_argument("--covered-zone-id", action="append", default=[],
                        help="Zone the CCTVs cover (Sensor.covered_zone_ids); repeat for several zones")
    parser.add_argument("--camera-zone", action="append", default=[], metavar="SENSOR=ZONE",
                        help="declare zone coverage for one subscribed camera; repeat as needed")
    parser.add_argument("--hazard-zone-id", help="registered KEEP_OUT Zone to watch for HazardEvents")
    parser.add_argument("--robot-id", action="append", default=[],
                        help="robot blocked by the HazardEvent; repeat for several robots")
    parser.add_argument("--camera-calib", type=Path,
                        help="camera calibration JSON (see camera_calib.py); overrides --scene")
    parser.add_argument("--scene", type=Path, default=DEFAULT_SCENE,
                        help="MuJoCo scene that defines the CCTV poses when no --camera-calib is given")
    args = parser.parse_args()
    args.topic = args.topic or [DEFAULT_TOPIC]
    args.model = args.model or DEFAULT_MODELS[args.detector]
    for topic in args.topic:
        if not topic.startswith("/") or not topic.endswith("/image_raw"):
            parser.error(f"--topic must be an absolute .../image_raw topic: {topic}")
    if len(set(args.topic)) != len(args.topic):
        parser.error("--topic values must be distinct")
    if args.max_frames is not None and args.max_frames <= 0:
        parser.error("--max-frames must be positive")
    if args.num_beams <= 0:
        parser.error("--num-beams must be positive")
    if args.num_beams != 3 and args.detector != "florence2":
        parser.error("--num-beams applies to florence2 only")
    if args.max_saved_misses <= 0:
        parser.error("--max-saved-misses must be positive")
    for name in ("duration_seconds", "idle_timeout_seconds", "max_frame_age_ms"):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(f"--{name.replace('_', '-')} must be positive and finite")
    if (args.covered_zone_id or args.camera_zone or args.hazard_zone_id or args.robot_id) and not args.backend_url:
        parser.error("--covered-zone-id, --hazard-zone-id and --robot-id need --backend-url")
    if args.backend_url and not (args.covered_zone_id or args.camera_zone):
        parser.error("--backend-url needs at least one --covered-zone-id")
    if bool(args.hazard_zone_id) != bool(args.robot_id):
        parser.error("--hazard-zone-id and --robot-id must be given together")
    if args.backend_url:
        client = BackendClient(args.backend_url, token=os.getenv("BACKEND_API_TOKEN"))
        zones = client.zones()
        coverage = {topic.strip("/").split("/")[0]: list(args.covered_zone_id) for topic in args.topic}
        for entry in args.camera_zone:
            sensor_id, separator, zone_id = entry.partition("=")
            if not separator or sensor_id not in coverage or not zone_id:
                parser.error("--camera-zone needs a subscribed SENSOR and a ZONE")
            if zone_id not in coverage[sensor_id]:
                coverage[sensor_id].append(zone_id)
        unknown = sorted({zone for zone_ids in coverage.values() for zone in zone_ids}
                         - {zone["zone_id"] for zone in zones})
        if unknown:
            parser.error(f"--covered-zone-id not registered in the backend: {', '.join(unknown)}")
        args.backend = {"client": client, "zones": zones, "coverage": coverage,
                        "cameras": fixed_cameras(args.topic, args.camera_calib, args.scene)}
    if args.hazard_zone_id:
        if not any(args.hazard_zone_id in zone_ids for zone_ids in coverage.values()):
            parser.error("--hazard-zone-id needs at least one camera covering that zone")
        args.hazard = {"client": client, "zone_id": args.hazard_zone_id, "robot_ids": args.robot_id,
                       "ring": keep_out_ring(client.zone(args.hazard_zone_id))}
    if args.preview_port is not None and (args.preview_jpeg is None or not 1 <= args.preview_port <= 65535):
        parser.error("--preview-port requires --preview-jpeg and a valid TCP port")
    if args.amr_fusion_preview:
        fixed_topics = [topic for topic in args.topic if topic != "/amr_camera/image_raw"]
        if args.backend_url or not fixed_topics or "/amr_camera/image_raw" not in args.topic or not args.camera_calib:
            parser.error("--amr-fusion-preview requires AMR + fixed CCTV topics and --camera-calib, without --backend-url")
        args.preview_cameras = fixed_cameras(fixed_topics, args.camera_calib)
    if args.preview_topic is not None and (args.preview_jpeg is None or args.preview_topic not in args.topic):
        parser.error("--preview-topic requires --preview-jpeg and a subscribed topic")
    if args.preview_jpeg is not None and args.preview_topic is None:
        if args.amr_fusion_preview:
            args.preview_topic = "/amr_camera/image_raw"
        elif len(args.topic) == 1:
            args.preview_topic = args.topic[0]
        else:
            parser.error("--preview-jpeg with multiple cameras requires --preview-topic")
    if args.device == "cpu" and args.detector != "rtdetr":
        parser.error("CPU mode is supported by RT-DETR")
    if args.device == "cuda" and not torch.cuda.is_available():
        raise SystemExit("CUDA is unavailable. Run with ROS 2 and CUDA PyTorch in the same Python environment.")
    if args.device == "mps" and not torch.backends.mps.is_available():
        raise SystemExit("MPS is unavailable. Use a macOS PyTorch build with Apple GPU support.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.save_misses_dir is not None:
        args.save_misses_dir.mkdir(parents=True, exist_ok=True)
    if args.preview_jpeg is not None:
        args.preview_jpeg.parent.mkdir(parents=True, exist_ok=True)
    print(f"Loading {args.detector} {args.model} on {args.device}...", flush=True)
    options = {"num_beams": args.num_beams} if args.detector == "florence2" else {"device": args.device}
    detector = DETECTORS[args.detector](args.model, **options)

    rclpy.init()
    node = None
    executor = MultiThreadedExecutor(num_threads=2)
    preview_server = None
    try:
        if args.preview_port is not None:
            args.preview_jpeg.unlink(missing_ok=True)
            preview_server = serve_preview(args.preview_jpeg, args.preview_port)
        node = CameraDetector(detector, args)
        executor.add_node(node)
        while rclpy.ok() and not node.finished:
            executor.spin_once(timeout_sec=0.1)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except Exception:
        if node is not None:
            node.stop_reason = "error"
        raise
    finally:
        if preview_server is not None:
            preview_server.shutdown()
            preview_server.server_close()
        executor.shutdown()
        if node is not None:
            node.close()
            node.destroy_node()
        rclpy.try_shutdown()
    if node is not None and node.stop_reason == "input_timeout":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
