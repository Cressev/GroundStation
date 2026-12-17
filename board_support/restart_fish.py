"""通过已认证 SSH 的标准输入执行。仅支持本项目 9999 的核验、服务重启及整板重启。"""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


PICO_LAUNCH = '/root/catkin_ws/src/pico_stereo/launch/dual_fish_bringup.launch.py'
DIRECT_LAUNCHES = {
    f'/root/{name}/src/pico_stereo/launch/dual_fish_bringup.launch.py': f'/root/{name}'
    for name in ('fish-pwm', 'fish-pwm-pair', 'fish-pwm-trim')
}
SINGLE_REF = '/home/orangepi/groundstation_server/single_fish_server/ref/'


def require(condition, reason):
    """身份或权限不明确时拒绝操作。"""
    if not condition:
        raise RuntimeError(reason)


def argv(pid):
    """读取进程的真实参数，不对进程名作模糊搜索。"""
    return Path('/proc', str(pid), 'cmdline').read_bytes().rstrip(b'\0').decode().split('\0')


def listener(variant):
    """核对 9999 唯一监听者及鱼型，启动时刻防止 PID 复用。"""
    output = subprocess.check_output(['ss', '-Hlnpt', 'sport = :9999'], text=True)
    ids = re.findall(r'pid=(\d+)', output)
    require(len(ids) == 1, '未发现唯一的 9999 服务')
    pid = int(ids[0])
    args = argv(pid)
    if variant == 'dual':
        require(args[1:3] == ['-m', 'gs_bridge.gs_bridge_node'], '不是双关节服务')
    else:
        status = '/home/orangepi/groundstation_server/single_fish_server/scripts/single_status_server.py'
        require(status in args[:3], '不是单关节服务')
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    ticks = Path('/proc', str(pid), 'stat').read_text().split()[21]
    return pid, '{}:{}:{}'.format(boot, pid, ticks)


def check_clients(pid, expected):
    """必须仍有原主连接，且不存在其他地面站的控制连接。"""
    rows = subprocess.check_output(['ss', '-Hntp', 'state', 'established', 'sport = :9999'], text=True)
    peers = set()
    for row in rows.splitlines():
        require('pid={},'.format(pid) in row, '控制连接归属不明')
        peers.add(row.split()[3])
    require(expected and expected[0] in peers, '无法核对原主连接，请使用直连网络')
    require(peers.issubset(expected), '另有控制连接，请先关闭其他地面站')


def parent(pid):
    """读取直接父进程。"""
    return int(Path('/proc', str(pid), 'stat').read_text().split(') ', 1)[1].split()[1])


def service_plan(pid, variant):
    """限定到本套启动树，双目保留现有 ROS 参数和环境，单目复用原启动脚本。"""
    owner = parent(pid)
    if variant == 'dual':
        args = argv(owner)
        require(len(args) >= 4 and args[:3] == ['/usr/bin/python3', '/opt/ros/humble/bin/ros2', 'launch']
                and (args[3] == PICO_LAUNCH or args[3] in DIRECT_LAUNCHES)
                and Path(args[3]).is_file(), '未识别双关节启动入口')
        proc = Path('/proc', str(owner))
        env = dict(item.split('=', 1) for item in (proc/'environ').read_text().split('\0') if item)
        cwd = os.readlink(proc/'cwd')
        if args[3] in DIRECT_LAUNCHES:
            root = DIRECT_LAUNCHES[args[3]]
            require(cwd == root and env.get('ROS_DOMAIN_ID') == '42'
                    and env.get('ROS_LOCALHOST_ONLY') == '1'
                    and env.get('COLCON_PREFIX_PATH', '').split(':')[0] == root+'/install',
                    '直驱工作区与运行环境不匹配')
            entry = root+'/src/pico_stereo/scripts/start_dual_fish.sh'
            require(Path(entry).is_file(), '未找到直驱启动脚本')
            # 服务重启仍走同版入口的单实例锁和 PWM 占用检查，保留原启动参数。
            args = ['/bin/bash', entry, *args[4:]]
        return owner, signal.SIGINT, args, env, cwd, '/root/dual_fish_bringup.log'
    owner = parent(owner)
    require(argv(owner) == ['/usr/bin/python3', SINGLE_REF+'run_service.py']
            and Path(SINGLE_REF+'start_server.sh').is_file(), '未识别单关节启动入口')
    return (owner, signal.SIGTERM, ['/bin/bash', SINGLE_REF+'start_server.sh'], None,
            '/home/orangepi', '/home/orangepi/groundstation_data/logs/restart.log')


def execute(variant, action, peers):
    """只读查询不产生写操作；执行操作必须再次确认原连接和监听者。"""
    require(variant in ('dual', 'single') and action in ('probe', 'check', 'service', 'board'), '未知请求')
    pid, identity = listener(variant)
    if action == 'probe':
        return identity
    if action in ('service', 'board'):
        require(peers and peers[0] == identity, '原服务已切换，请重新确认')
        peers = peers[1:]
    check_clients(pid, peers)
    if action in ('check', 'service'):
        owner, sig, args, env, cwd, log = service_plan(pid, variant)
        if action == 'check':
            return identity
        with open(log, 'ab') as output:
            require(listener(variant) == (pid, identity), '服务已切换')
            check_clients(pid, peers)
            os.kill(owner, sig)
            for _ in range(100):
                if not Path('/proc', str(owner)).exists() and not Path('/proc', str(pid)).exists():
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('原服务未正常退出，未强杀或重复启动')
            subprocess.Popen(args, env=env, cwd=cwd, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=output, stderr=output)
    else:
        service_plan(pid, variant)
        require(listener(variant) == (pid, identity), '服务已切换')
        check_clients(pid, peers)
        command = ['/sbin/reboot']
        if os.geteuid() != 0:
            command = ['sudo', '-n'] + command
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL)
    return identity


if __name__ == '__main__':
    try:
        print(execute(sys.argv[1], sys.argv[2], sys.argv[3:]), flush=True)
    except (OSError, ValueError, IndexError, RuntimeError, subprocess.SubprocessError) as error:
        print('拒绝或未完成：{}'.format(error), file=sys.stderr)
        sys.exit(1)
