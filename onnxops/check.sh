#!/usr/bin/env bash
set -eu
exe="$HOME/.local/bin/onnxops"
read -r line < "$exe"
py=${line#\#!}
py=${py% -I}
work=$(mktemp -d)
trap 'rm -f -- "$work/demo pose.onnx" "$work/bad.onnx"; rmdir "$work"' EXIT
cd "$work"
"$py" -I - <<'PY'
from onnx import helper as h, TensorProto, save, checker
def value(name):
    return h.make_tensor_value_info(name, TensorProto.FLOAT, [1])
nodes = [h.make_node("Relu", ["x"], ["a"]),
         h.make_node("Add", ["a", "x"], ["b"]),
         h.make_node("Relu", ["b"], ["y"])]
model = h.make_model(h.make_graph(nodes, "demo", [value("x")], [value("y")]),
                     opset_imports=[h.make_opsetid("", 18)])
checker.check_model(model)
save(model, "demo pose.onnx")
PY
out=$("$exe" "demo pose.onnx")
printf '%s\n' "$out"
expected=$(printf 'ONNX Opset：ai.onnx=18\n算子总数：3\n算子类型数：2\n算子类型\t数量\nRelu\t2\nAdd\t1')
[[ "${out#*$'\n'}" == "$expected" ]]
printf invalid >bad.onnx
for arg in bad.onnx missing.onnx; do
    code=0
    "$exe" "$arg" 2>/dev/null || code=$?
    [[ $code == 1 ]]
done
echo '验收通过'
