from __future__ import annotations
import argparse
from datetime import datetime
from pathlib import Path
from .pipeline import run


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        formatted = super()._format_usage(usage, actions, groups, prefix)
        return formatted.replace('usage:', '用法：', 1)


def main():
    parser = argparse.ArgumentParser(
        description='在本机运行 SQLite 数仓演示和 CSV 分析看板，可生成 dbt 模型草稿。',
        formatter_class=ChineseHelpFormatter,
        add_help=False,
    )
    parser._positionals.title = '位置参数'
    parser._optionals.title = '选项'
    parser.add_argument('-h', '--help', action='help', help='显示此帮助信息并退出')
    parser.add_argument('--output',type=Path,default=None,metavar='目录',help='指定本次运行的产物目录')
    parser.add_argument('--orders',type=int,default=120,metavar='数量',help='演示订单数量')
    parser.add_argument('--seed',type=int,default=7,metavar='种子',help='合成数据随机种子')
    parser.add_argument('--input-dir',type=Path,metavar='目录',help='按已说明的格式导入五份 UTF-8 电商 CSV')
    parser.add_argument('--serve',action='store_true',help='启动本地看板，支持 CSV 导入、字段说明编辑和 dbt 模型草稿')
    parser.add_argument('--port',type=int,default=8000,metavar='端口',help='看板服务端口')
    parser.add_argument('--host',default='127.0.0.1',metavar='地址',help='看板服务监听地址')
    args=parser.parse_args()
    if args.serve:
        from .server import serve
        serve(args.port, args.host)
        return
    output=args.output or Path('.demo-data')/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    from .sources import read_directory
    tables=read_directory(args.input_dir) if args.input_dir else None
    report=run(output,args.orders,args.seed,source_tables=tables)
    status = '通过' if report['status'] == 'passed' else '失败'
    print(f"{status}：{len(report['models'])} 个模型，{len(report['checks'])} 项检查；产物目录 {output.resolve()}")
    raise SystemExit(0 if report['status']=='passed' else 1)

if __name__=='__main__':main()
