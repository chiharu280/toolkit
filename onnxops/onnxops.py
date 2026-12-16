#!/usr/bin/env python3
"""Statically count ONNX graph nodes."""
import argparse
import sys
from collections import Counter
from pathlib import Path


def count(graph):
    counts = Counter()
    pending = [graph]
    while pending:
        for node in pending.pop().node:
            if not node.op_type:
                raise ValueError("节点缺少 op_type")
            domain = node.domain
            key = (domain + "::" if domain and domain != "ai.onnx" else "") + node.op_type
            counts[key] += 1
            for attr in node.attribute:
                if attr.HasField("g"):
                    pending.append(attr.g)
                pending.extend(attr.graphs)
    return counts


def main():
    parser = argparse.ArgumentParser(
        description="静态统计 ONNX 主图和嵌套子图的算子，不运行模型。",
        epilog='示例：onnxops "models/pose model.onnx"')
    parser.add_argument("model", type=Path, help="ONNX 文件的绝对或相对路径")
    path = parser.parse_args().model.absolute()
    try:
        import onnx
        from google.protobuf.message import DecodeError
    except ImportError as exc:
        sys.exit(f"onnxops: 无法加载 ONNX 依赖：{exc}")
    try:
        if not path.exists():
            sys.exit(f"onnxops: 文件不存在：{path}")
        if not path.is_file():
            sys.exit(f"onnxops: 不是普通文件：{path}")
        model = onnx.load(str(path), format="protobuf", load_external_data=False)
        if not model.HasField("graph") or model.ir_version <= 0:
            raise ValueError("缺少计算图或有效 IR 版本")
        if model.ir_version >= 3 and not model.opset_import:
            raise ValueError("缺少 opset_import")
        counts = count(model.graph)
    except OSError as exc:
        sys.exit(f"onnxops: 读取失败：{exc}")
    except (DecodeError, ValueError, TypeError, OverflowError) as exc:
        sys.exit(f"onnxops: ONNX 格式错误：{path}（{exc}）")
    versions = ", ".join(f"{x.domain or 'ai.onnx'}={x.version}" for x in model.opset_import)
    print(f"模型路径：{path}")
    print(f"ONNX Opset：{versions or '未声明'}")
    print(f"算子总数：{counts.total()}")
    print(f"算子类型数：{len(counts)}")
    print("算子类型\t数量")
    for name, number in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        print(f"{name}\t{number}")


if __name__ == "__main__":
    main()
