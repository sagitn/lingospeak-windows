"""GPU/OCR 探测：输出单行 JSON，供 web_admin /api/gpu 使用。"""
import json
import os
import sys


def _ensure_nvidia_path():
    # CUDA DLL（pip 包 cublas/cudnn/cufft 等）目录注入 PATH，import 前执行才生效
    try:
        import site, glob
        for sp in site.getsitepackages():
            for p in glob.glob(os.path.join(sp, 'nvidia', '*', 'bin')):
                if p not in os.environ.get('PATH', '').split(os.pathsep):
                    os.environ['PATH'] = p + os.pathsep + os.environ['PATH']
    except Exception:
        pass


def main():
    out = {}
    _ensure_nvidia_path()
    try:
        import onnxruntime as ort
        out['ort_version'] = ort.__version__
        out['providers'] = ort.get_available_providers()
    except Exception as e:
        out['error'] = 'onnxruntime 不可用: %r' % e
        print(json.dumps(out, ensure_ascii=False))
        return
    try:
        import numpy as np
        try:
            import rapidocr_onnxruntime as rr
            rmod = 'rapidocr_onnxruntime'
        except ImportError:
            import rapidocr as rr
            rmod = 'rapidocr'
        mdir = os.path.join(os.path.dirname(rr.__file__), 'models')
        det = next((f for f in sorted(os.listdir(mdir))
                    if 'det' in f and f.endswith('.onnx')), None)
        if not det:
            out['probe'] = {'error': '未找到 det 模型于 ' + mdir}
        else:
            so = ort.SessionOptions()
            so.log_severity_level = 3
            provs = out['providers']
            gpu_ep = next((e for e in ('DmlExecutionProvider',
                                       'CUDAExecutionProvider')
                           if e in provs), None)
            sess = ort.InferenceSession(
                os.path.join(mdir, det), sess_options=so,
                providers=([gpu_ep] if gpu_ep else [])
                          + ['CPUExecutionProvider'])
            attached = sess.get_providers()
            infer = True
            try:
                name = sess.get_inputs()[0].name
                sess.run(None, {name: np.zeros((1, 3, 64, 64), dtype=np.float32)})
            except Exception as e:
                infer = '推理失败: %s' % e
            out['probe'] = {'model': det, 'attached': attached, 'infer': infer,
                            'rapidocr': rmod, 'gpu_ep': gpu_ep}
    except Exception as e:
        out['probe'] = {'error': repr(e)}
    print(json.dumps(out, ensure_ascii=False))


main()
