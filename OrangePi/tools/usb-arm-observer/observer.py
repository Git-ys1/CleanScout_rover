"""Windows USB side-view observer. No serial, robot commands or depth estimates."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import time

import cv2
from comtypes import GUID, client
from comtypes.persist import IPropertyBag
from pygrabber.dshow_graph import FilterGraph, FilterType, VideoInput, qedit
from pygrabber.dshow_ids import DeviceCategories


def select_camera(graph, name, usb_id):
    enumerator = graph.system_device_enum.system_device_enum.CreateClassEnumerator(
        GUID(DeviceCategories.VideoInputDevice), dwFlags=0)
    devices, matches = [], []
    while True:
        moniker, count = enumerator.Next(1)
        if not count:
            break
        bag = moniker.BindToStorage(0, 0, IPropertyBag._iid_).QueryInterface(IPropertyBag)
        friendly = bag.Read('FriendlyName', pErrorLog=None)
        path = bag.Read('DevicePath', pErrorLog=None)
        devices.append(dict(name=friendly, path=path))
        if friendly == name and usb_id.lower() in path.lower():
            matches.append((moniker, friendly, path))
    if len(matches) != 1:
        raise RuntimeError('Target USB camera missing or ambiguous; no fallback. '
                           + json.dumps(devices, ensure_ascii=False))
    moniker, friendly, path = matches[0]
    # Bind the exact enumerated moniker, not an OpenCV camera index.
    instance = moniker.BindToObject(0, 0, qedit.IBaseFilter._iid_).QueryInterface(qedit.IBaseFilter)
    source = VideoInput((instance, friendly), graph.capture_builder)
    graph.filters[FilterType.video_input] = source
    graph.filter_graph.AddFilter(source.instance, friendly)
    return source, devices, path


def save_image(path, frame):
    temporary = path.with_name(path.stem + '.pending.jpg')
    if not cv2.imwrite(str(temporary), frame):
        raise RuntimeError('Cannot save camera image: ' + str(path))
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', default='USB2.0 PC CAMERA')
    parser.add_argument('--usb-id', default='vid_1908&pid_2310')
    parser.add_argument('--seconds', type=float, default=0, help='0 = until Q/Esc/window close')
    parser.add_argument('--output', required=True)
    parser.add_argument('--no-preview', action='store_true')
    args = parser.parse_args()
    if args.seconds < 0:
        parser.error('--seconds must be non-negative')
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    graph = FilterGraph()
    latest, frame_times = [], []
    started = time.monotonic()
    start_wall = datetime.now().astimezone().isoformat()
    summary = dict(ok=False, backend='DirectShow exact moniker / pygrabber',
                   motion_commands=0, start_time=start_wall, mirrored_by_script=False,
                   depth_available=False, orientation='native, DIB bottom-up corrected')
    window = 'USB arm side view - Q/Esc exit, S snapshot'
    try:
        source, devices, path = select_camera(graph, args.name, args.usb_id)
        # The library's min/max labels can be reversed by a driver's intervals.
        formats = source.get_formats()
        summary.update(device_name=args.name, device_path=path, devices=devices,
                       supported_formats=formats, default_format_size=source.get_current_format())
        (output / 'device.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')

        def received(frame):
            if frame is not None and frame.size:
                latest[:] = [frame]
                frame_times.append(time.monotonic())
            graph.grab_frame()

        graph.add_sample_grabber(received)
        graph.add_null_render()
        graph.prepare_preview_graph()
        graph.run()
        graph.grab_frame()
        print('CAMERA_SOURCE ' + json.dumps(dict(name=args.name, path=path)), flush=True)
        if not args.no_preview:
            cv2.namedWindow(window, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(window, 960, 520)
        displayed, last_save = 0, 0.0
        capture_start = None
        while True:
            client.PumpEvents(.005)
            now = time.monotonic()
            if not latest:
                if now - started > 10:
                    raise RuntimeError('No real USB frames: check camera occupancy, permissions and connection.')
                continue
            if now - frame_times[-1] > 3:
                raise RuntimeError('USB camera stopped supplying new frames; no fallback or stale success.')
            if capture_start is None:
                capture_start = frame_times[0]
                save_image(output / 'usb_camera_sample.jpg', latest[0])
                print('CAMERA_READY ' + json.dumps(dict(size=list(latest[0].shape[1::-1]),
                      sample=str(output / 'usb_camera_sample.jpg'))), flush=True)
            if len(frame_times) != displayed:
                displayed = len(frame_times)
                if not args.no_preview:
                    view = latest[0].copy()
                    cv2.putText(view, 'USB 1908:2310 | external observation only',
                                (8, 22), cv2.FONT_HERSHEY_SIMPLEX, .45, (0, 255, 0), 1)
                    cv2.imshow(window, view)
                if now - last_save >= 2:
                    save_image(output / 'latest.jpg', latest[0])
                    last_save = now
            if not args.no_preview:
                key = cv2.waitKey(1) & 255
                if key in (27, ord('q'), ord('Q')):
                    break
                if key in (ord('s'), ord('S')):
                    save_image(output / ('snapshot-' + datetime.now().strftime('%H%M%S-%f') + '.jpg'), latest[0])
                if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                    break
            if args.seconds and now - capture_start >= args.seconds:
                break
        save_image(output / 'last.jpg', latest[0])
        summary['ok'] = True
    except KeyboardInterrupt:
        summary['stop_reason'] = 'operator_stop'
    except Exception as exc:
        summary['error'] = str(exc)
        print('CAMERA_ERROR ' + str(exc), flush=True)
    finally:
        graph.stop()
        graph.remove_filters()
        if not args.no_preview:
            cv2.destroyAllWindows()
        duration = frame_times[-1] - frame_times[0] if len(frame_times) > 1 else 0
        summary.update(valid_frames=len(frame_times), frame_span_seconds=duration,
                       measured_fps=(len(frame_times) - 1) / duration if duration else 0,
                       end_time=datetime.now().astimezone().isoformat(),
                       actual_size=None if not latest else list(latest[0].shape[1::-1]),
                       preview_consumed_same_source=not args.no_preview and bool(latest))
        (output / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        (output / 'frame_times.json').write_text(json.dumps(
            [round(t - frame_times[0], 6) for t in frame_times]), encoding='utf-8')
        print('CAMERA_SUMMARY ' + json.dumps(summary), flush=True)
    return 0 if summary['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
