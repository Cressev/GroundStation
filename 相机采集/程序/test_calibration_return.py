import queue, threading, unittest
from camera_gui import CameraApp
class Var:
 def __init__(self,v=False): self.value=v
 def get(self): return self.value
 def set(self,v): self.value=v
class Button:
 def configure(self,**kw): self.state=kw.get('state')
class Root:
 def __init__(self): self.jobs=[];self.raised=False
 def deiconify(self): pass
 def lift(self): self.raised=True
 def after(self,delay,fn): self.jobs.append((delay,fn))
class ReturnTest(unittest.TestCase):
 def test_calibration_return(self):
  a=object.__new__(CameraApp);a.events=queue.Queue();a.events.put(('calibration_finished',0));a.calibration_process=object();a.calibration_cancel_requested=False;a.calibration_stop_btn=Button();a.calibration_buttons=[Button(),Button()];a.start_btn=Button();a.refresh_btn=Button();a.preview_btn=Button();a.status=Var();a.log_line=lambda x:None;a.root=Root();a.vars=[Var(True),Var(False),Var(False)];a.frames_lock=threading.Lock();a.latest_frames={};a.preview=None;a.process=None;a.start_preview=lambda:None
  a.poll();self.assertIsNone(a.calibration_process);self.assertTrue(a.root.raised);self.assertTrue(any(fn==a.start_preview for _,fn in a.root.jobs));self.assertIn('标定完成',a.status.get())
class CancellationTest(unittest.TestCase):
 def test_cancel_status(self):
  a=object.__new__(CameraApp);a.events=queue.Queue();a.events.put(('calibration_finished',1));a.calibration_process=object();a.calibration_cancel_requested=True;a.calibration_stop_btn=Button();a.calibration_buttons=[Button(),Button()];a.start_btn=Button();a.refresh_btn=Button();a.preview_btn=Button();a.status=Var();a.log_line=lambda x:None;a.root=Root();a.vars=[Var(False),Var(False),Var(False)];a.frames_lock=threading.Lock();a.latest_frames={};a.preview=None;a.process=None;a.start_preview=lambda:None
  a.poll();self.assertIn('已停止',a.status.get());self.assertEqual(a.calibration_stop_btn.state,'disabled')
if __name__=='__main__': unittest.main()
