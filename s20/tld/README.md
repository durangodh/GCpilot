# Traffic light display

`tld.py` shows the traffic light the road camera sees at the top middle of the driving screen
(settings -> Display and alerts -> Traffic light display, off by default). Display only: nothing goes to the controls.

`tld_640.onnx`: YOLOv8n, 640 x 640, classes Green / Left / Red / Speed_Sign / Yellow.

- Trained on the "original-korean-traffic-light" dataset (version 4) by Min Yong Park on Roboflow Universe,
  licensed CC BY 4.0.
- Trained and exported with Ultralytics YOLOv8 (AGPL-3.0); the weights carry that license.
