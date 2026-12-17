"""双目鱼 2 控制桥监视。仅观察已发布的状态，不是 PWM 确认。"""


class DirectLink:
    """支持带控制代数的 trim 服务及只提供公共发布计数的 pair 服务。"""

    TIMEOUT = 2.5

    def __init__(self):
        self.count = self.last_state = self.session = self.epoch = None
        self.stop(fault=True)

    def stop(self, fault=False):
        """停止时丢弃等待项，不把未完成的动作带到下一次启动。"""
        if fault:
            self.issued = None
        self.waiting = self.arm_at = self.expected = None

    def arm(self, now):
        """只在首次显式启控并已成功发送 arm 后调用。"""
        self.stop()
        if self.epoch is not None:
            # 用户可以在两次 2 Hz 回报之间启、停、再启，桥每次 arm 都会递增。
            self.expected = (self.issued or self.epoch) + 1
            self.issued = self.expected
            self.arm_at = now

    def sent(self, now):
        """连续控制时只记最早未见发布进展的时间，避免被新指令刷新。"""
        if self.count is not None and self.waiting is None:
            self.waiting = now

    def observe(self, state, received, active):
        """公共计数只作停滞检测，不能证明某个客户端或某条指令已被接受。"""
        count = state.get('ack_count')
        if type(count) is not int or count < 0:
            return
        reason = None
        if self.count is not None:
            if count < self.count and active:
                reason = '控制桥发布计数回退'
            if count > self.count and self.waiting is not None and received >= self.waiting:
                self.waiting = None
        self.count, self.last_state = count, received
        token = state.get('tail_preview_token')
        if isinstance(token, str):
            fields = token.split(':')
            if (len(fields) == 3 and fields[1].isascii() and fields[1].isdigit()
                    and len(fields[1]) <= 16):
                session, epoch = fields[0], int(fields[1])
                if session != self.session or (self.issued is not None and epoch >= self.issued):
                    self.issued = None
                if active and self.expected is not None:
                    if session != self.session or epoch > self.expected or (
                            self.arm_at is None and epoch != self.expected):
                        reason = f'控制桥会话或控制代数发生变化（预期 {self.expected}，收到 {epoch}）'
                    elif epoch == self.expected:
                        self.arm_at = None
                self.session, self.epoch = session, epoch
        return reason

    def check(self, now):
        """静止或持续同一运动无需周期重发；状态本身仍应以 2 Hz 回报。"""
        for started, message in (
            (self.last_state, '控制桥状态中断'),
            (self.arm_at, '控制桥未更新启控代数'),
            (self.waiting, '控制桥发布计数未增加'),
        ):
            if started is not None and now - started >= self.TIMEOUT:
                return f'{message}（{now-started:.1f} 秒，ack_count={self.count}）'
