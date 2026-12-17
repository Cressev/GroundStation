"""Independent, non-modal live views. Only the Tk thread touches this module."""
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk


class ZoomView:
    def __init__(self, parent, name, on_close):
        win = self.window = tk.Toplevel(parent)
        win.title(name + ' · 放大预览')
        win.geometry(f'{min(1040, int(win.winfo_screenwidth()*.78))}x{min(800, int(win.winfo_screenheight()*.80))}')
        win.minsize(470, 320)
        win.protocol('WM_DELETE_WINDOW', self.close)
        self.on_close = on_close
        self.source = self.photo = self.pending = self.drag = None
        self.message = '等待预览画面'
        self.factor = 1.0
        self.cx = self.cy = .5
        self.fullscreen = False
        bar = ttk.Frame(win, padding=(8,6))
        bar.pack(fill='x')
        self.info = ttk.Label(bar, text=name)
        self.info.pack(side='left', fill='x', expand=True)
        ttk.Button(bar,text='－',width=4,command=lambda:self.zoom(.8)).pack(side='left')
        self.percent = ttk.Label(bar,text='100%',width=7,anchor='center')
        self.percent.pack(side='left')
        ttk.Button(bar,text='＋',width=4,command=lambda:self.zoom(1.25)).pack(side='left')
        ttk.Button(bar,text='适应窗口',width=9,command=self.fit).pack(side='left',padx=6)
        self.full_btn = ttk.Button(bar,text='全屏',width=8,command=self.toggle_full)
        self.full_btn.pack(side='left')
        self.canvas = c = tk.Canvas(win,background='#12181f',highlightthickness=0,width=1,height=1)
        c.pack(fill='both', expand=True)
        self.image_item = c.create_image(0,0,anchor='center')
        self.text_item = c.create_text(0,0,fill='#d8e4ee',justify='center',font=('Microsoft YaHei UI',11))
        ttk.Label(win, text='滚轮缩放    拖动画面平移    双击或 F11 切换全屏    Esc 返回',
                  anchor='center',padding=5).pack(fill='x')
        c.bind('<Configure>', self.schedule)
        c.bind('<MouseWheel>',self.wheel)
        c.bind('<ButtonPress-1>',self.press)
        c.bind('<B1-Motion>',self.pan)
        c.bind('<ButtonRelease-1>',self.release)
        c.bind('<Double-Button-1>',self.toggle_full)
        win.bind('<F11>',self.toggle_full)
        win.bind('<Escape>',self.escape)
        win.bind('<Key-0>',self.fit)
        c.focus_set()
        self.schedule()

    def show(self):
        self.window.deiconify()
        self.window.lift()
        self.canvas.focus_set()

    def update_image(self, frame, message=''):
        self.source = frame
        self.message = message
        self.schedule()

    def schedule(self, event=None):
        if self.pending is None:
            self.pending = self.window.after(12,self.draw)

    def extent(self):
        w,h = max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        iw,ih = self.source.size
        scale = min(w/iw,h/ih)*self.factor
        return w,h,iw*scale,ih*scale

    def draw(self):
        self.pending = None
        c = self.canvas
        w,h = c.winfo_width(),c.winfo_height()
        if w<2 or h<2:
            return
        c.coords(self.image_item,w/2,h/2)
        c.coords(self.text_item,w/2,h/2)
        c.itemconfigure(self.text_item,text=self.message,width=max(100,w-56))
        self.percent.configure(text=f'{self.factor:.0%}')
        if self.source is None:
            c.itemconfigure(self.image_item,image='')
            self.photo = None
            return
        w,h,dw,dh = self.extent()
        rx,ry = min(.5,w/(2*dw)),min(.5,h/(2*dh))
        self.cx = min(1-rx,max(rx,self.cx))
        self.cy = min(1-ry,max(ry,self.cy))
        iw,ih = self.source.size
        box = (max(0,(self.cx-rx)*iw), max(0,(self.cy-ry)*ih),
               min(iw,(self.cx+rx)*iw), min(ih,(self.cy+ry)*ih))
        # Resample just the visible crop even at 8x zoom.
        size = (max(1,min(w,round(dw))),max(1,min(h,round(dh))))
        view = self.source.resize(size, Image.Resampling.BILINEAR, box=box)
        photo = ImageTk.PhotoImage(view,master=self.window)
        c.itemconfigure(self.image_item,image=photo)
        self.photo = photo

    def fit(self,event=None):
        self.factor = 1.0
        self.cx = self.cy = .5
        self.canvas.configure(cursor='')
        self.schedule()

    def zoom(self,step,point=None):
        if self.source is None:
            return
        w,h,dw,dh = self.extent()
        factor = min(8.,max(1.,self.factor*step))
        if factor <= 1.001:
            self.fit()
            return
        if point:
            x,y = point
            self.cx += (x-w/2)*(1-self.factor/factor)/dw
            self.cy += (y-h/2)*(1-self.factor/factor)/dh
        self.factor = factor
        self.canvas.configure(cursor='fleur')
        self.schedule()

    def wheel(self,event):
        self.zoom(1.25 if event.delta>0 else .8,(event.x,event.y))
        return 'break'

    def press(self,event):
        self.drag = event.x,event.y

    def pan(self,event):
        if self.drag and self.source is not None and self.factor>1:
            _,_,dw,dh = self.extent()
            self.cx += (self.drag[0]-event.x)/dw
            self.cy += (self.drag[1]-event.y)/dh
            self.drag = event.x,event.y
            self.schedule()

    def release(self,event):
        self.drag = None

    def toggle_full(self,event=None):
        self.fullscreen = not self.fullscreen
        self.window.attributes('-fullscreen',self.fullscreen)
        self.full_btn.configure(text='退出全屏' if self.fullscreen else '全屏')
        self.canvas.focus_set()
        return 'break'

    def escape(self,event=None):
        if self.fullscreen:
            self.toggle_full()
        else:
            self.close()
        return 'break'

    def close(self):
        if self.pending is not None:
            self.window.after_cancel(self.pending)
            self.pending = None
        self.on_close()
        self.window.destroy()
        self.source = self.photo = None
