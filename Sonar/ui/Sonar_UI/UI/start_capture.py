import tkinter as tk
from application.main import SerialAssistant

if __name__ == '__main__':
    root = tk.Tk()
    app = SerialAssistant(root)
    app.port_box.set('COM7')
    app.open_port()
    app.size_enabled.set(True)
    app.reset_size()
    app.open_capture()
    root.mainloop()
