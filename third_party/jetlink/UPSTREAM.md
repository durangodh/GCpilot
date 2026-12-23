# jetlink

Runs a driving model on another computer. Source: https://github.com/zoompilot/jetlink at
194ff6dc71cd27282378fff155e94daa7770152b (0.3.0a1), MIT (LICENSE), with the reference's extensions: graph-stateful models
and recurrent state kept on the GPU (TensorRT).

Only what the LAN link uses is here. Left out: the USB transports, the other runtimes
(onnxruntime, tinygrad), the model registry, the control socket and suspend.
Environment variables are named JETLINK_TRT_*.

Used by selfdrive/modeld/big_model.py (phone) and tools/jetson (Jetson).
