---
title: "JYYOS_LABS  — GPT-2 并行化"
date: "2026-12-20T22:46:17+08:00"
---
GPT-2 是一个基于 `Transformer` 架构的小参数模型，我们先[下载](https://box.nju.edu.cn/f/ca18466ad6054f2d85c3/)GPT-2 的模型权重数据文件，编译训练框架 `gpt.c` 生成可执行文件，运行时将 `gpt2_124M.bin` 读进内存做相应的训练计算，这样我们就训练出了一个能“预测下一个 token”的小模型。[实验要求](https://jyywiki.cn/OS/2024/labs/M3.md)我们优化推理过程，找出其中最耗时的函数（算子），利用多处理器将其并行化，以提高性能。

## Transformer 架构和 gpt.c 训练框架
Transformer 是典型的 `decoder-only` 结构，一个 `token` 经过预处理（词矩阵嵌入、位置矩阵嵌入）后，经过多层 `decoder` ，在顶层模块产出一个最终向量。我们将产出的向量与词嵌入矩阵相乘，得到每一个词的 `概率分数`，挑选 `top-k`（分数最高的 k 个词），在其中随机采样，就输出了一个 `预测 token`。我们将这次的输出拼接到输入序列后，让模型做下一次预测。其中每一个 `decoder` 结构相同，由掩码自注意力（masked self-attention）和前馈神经网络（feed-forward neural network）两部分组成。
- encoder（预处理）是做矩阵相乘，词矩阵嵌入将这个 token 转换为矩阵中某一行的（在此实验中是 768 维）多维向量，位置矩阵嵌入给了这个词具体的编号，区分了 `[hello, world]` 和 `[world, hello]`。
- 自注意力层中，`masked` 指的是模型会保留对当前位置之前 token 的理解，而不会偷看后面输入序列的 token，而 `self-attention`，是通过 `query`、`key`、`value` 三个向量的计算，得到自注意力输出的。
- 随机采样，将概率排在 0 ~ 1 的数轴上，投一个 0 ~ 1 之间的随机数 coin，看 coin 落在哪一块上，此实验中 coin 定死了，所以此实验中只要输入相同，输出也会相同。

我没有 LLM 相关的知识储备，甚至线性代数都没有系统学过，在这里写太多显然是不负责的，所以推荐阅读 [The Illustrated GPT-2](https://jalammar.github.io/illustrated-gpt2/)。
回到实验代码，GPT-2 的推理过程也遵循着此架构，`main` 函数中，`gpt2_forward` 作为入口函数，经过 `encoder` 预处理，L 层（每层都是一系列算子）的前向传播后，最后 `softmax` 得到词表概率分布（probs），选择其中第 t 个，做概率采样（sample_mult）后就得到了 `next_token`。算子中大多是向量、矩阵、方差等数学计算~~我线代都没学过的别问我~~。
![1006](./attachments/assets/file-20261220175552105.png)

## 计算耗时，找到高耗时算子
用 macOS 自带的 `/usr/bin/time` 外部计时命令，来计算 `gpt.c` 可执行文件的运行耗时：
```bash
/usr/bin/time -p 可执行文件 [参数]
```

![951](./attachments/assets/file-20261220182818589.png)
- real：实际经过的时间
- user：用户态 CPU 消耗的时间（比如两个线程各用了 2s，那用户态时间就是 4s）
- sys：内核态 CPU 消耗的时间

我们知道了串行的 gpt 代码的时间。
接下来我们要知道是哪一个函数（算子）拖慢了整体的时间，我们用到 macOS 的 `sample` 工具，Linux 下用 `perf`。
> `sample` 是 macOS 内置的命令行性能分析工具（位于 `/usr/bin/sample`），用于对正在运行的进程进行**周期性调用栈采样**。它和“活动监视器（Activity Monitor）”里右键菜单的 **“对进程采样（Sample Process）”** 底层使用的是同一套机制。

```bash
sample <pid> [duration [samplingInterval]] [options]
```
需要注意的是，我们要给编译命令加上 `-fno-inline` 编译选项，如果不加，编译器会做`函数内联`，我们最后采样只能发现 `gpt2_forward()` 耗时最长（但这是显然的，我们需要知道具体是哪个算子）。
采样 10s，每 1ms 一次，把输出结果写入一个文本文件中：
```bash
./gpt-64 31373 612 > /dev/null & sample $! 10 1 -mayDie -file /tmp/gpt.sample.txt
```
在文本文件中找调用栈中最耗时的函数：
```bash
grep -A 20 "Sort by top of stack" /tmp/gpt.sample.txt
```
![957](./attachments/assets/file-20261220184629540.png)
OK 了，到这里我们知道 `matmul_forward` 是问题的根源，我们把它并行化就可以了。
## 并行化之生产者-消费者问题
先看标准的生产者-消费者模板代码：
```c
int n, depth = 0;
mutex_t lk = MUTEX_INIT();
cond_t cv = COND_INIT();
 
#define CAN_PRODUCE (depth < n)
#define CAN_CONSUME (depth > 0)

void T_produce() {
    while (1) {
        mutex_lock(&lk);

        while (!CAN_PRODUCE) {
            cond_wait(&cv, &lk);
            // We are here if the thread is being waked up, with
            // the mutex being acquired. Then we check once again,
            // and move out of the loop if CAN_PRODUCE holds.
        }

        // We still hold the mutex--and we check again.
        assert(CAN_PRODUCE);

        printf("(");
        depth++;

        cond_broadcast(&cv);
        mutex_unlock(&lk);
    }
}

void T_consume() {
    while (1) {
        mutex_lock(&lk);

        while (!CAN_CONSUME) {
            cond_wait(&cv, &lk);
        }

        printf(")");
        depth--;

        cond_broadcast(&cv);
        mutex_unlock(&lk);
    }
}
```
同步问题是多线程并发跑时，因为执行顺序不确定，需要约定好“谁先谁后、什么时候才能往下走”。对于同步变量，这个例子中是 depth，我们要用互斥锁保护住，不能让多个线程同时“改”一个同步变量，如果我们刚判断 depth > 0，在准备进入 cond_wait 时，depth 被一个线程 -1，在进入睡眠前就触发了 signal，那这就成了一个空信号，等线程真正进入睡眠后，永远不会被唤醒，死锁了。
```c
void matmul_forward(float* out,
                    float* inp, float* weight, float* bias,
                    int B, int T, int C, int OC) {
    // most of the running time is spent here and in matmul_backward
    // OC is short for "output channels"
    // inp is (B,T,C), weight is (OC, C), bias is (OC)
    // out will be (B,T,OC)
    for (int b = 0; b < B; b++) {
        for (int t = 0; t < T; t++) {
          for(int o = 0 ; o < OC ; o++){
           //计算逻辑...
          } 
        }
    }
}
```
`matmul_forward` 是一个维度转换算子，其中 B = batch_size，T = sequence_length，C = channels，V = vocab_size，OC = output_channels。
![594](./attachments/assets/file-20261220191723858.png)
接下来我们来考虑如何切分，分给实验要求的 4 个线程，因为此实验中，B 和 T 都很小（B = 1，T = 10），而 OC 非常大（本题中是 768），所以我们自然应该切分 OC。切分的说法听着很奇怪？我们回到生产者，消费者的问题，当程序串行执行到 `matmul_forward` 的时候，`matmul_forward` 自然地充当了生产者，它生产了 OC 个待消费的“物品”，我们有 4 个线程（消费者），它们来抢夺这 OC 个“物品”，已知消费者必须抢到锁之后才有资格去抢物品（不过有资格不代表能抢到），如果每个消费者每次只能`抢一个物品`，那么`抢锁`会非常频繁，对应在时间上，在“sys”的内核态上的耗时会陡增！所以好的做法是将每一行的 OC 切成 4 份（因为有 4 个线程，这样才能最大化利用线程），一个消费者一次性可以消费“OC/4”个物品，这样解决了不用频繁抢锁的问题。
消费者去哪里抢物品呢？我们需要一个数据结构来存生产者每次生产的“OC/4”个物品，由于这里只是单纯的数学计算，对于生成和消费的顺序没有要求，不要求先生产的先消费，所以我们可以用一个栈来暂存物品（用队列也行，但 C 中的队列写起来很烦）。
![935](./attachments/assets/file-20261220194157912.png)

刚才提到，抢到锁只代表消费者有资格去抢物品，但是能不能抢到，就涉及到了 `条件变量` 的问题了：生产者必须等栈中 `not_full` 的时候才能继续生产（否则线程 sleep，让出 CPU），消费者必须等栈中 `not_empty` 的时候才能去抢，所以我们应该用到这两个条件变量。我们之后的算子依赖 `matmul_forward` 函数的计算结果，我们用 `remain = B * T * 4` 记录分配的组数，当 remain == 0 的时候，继续串行到下一个算子。如果在 `matmul_forward` 所在的生产者线程中用一个 `while (remain > 0)` 循环来阻塞，那么这个线程会一直空转，浪费 CPU 资源。应该怎么让生产者线程在消费者还没算完的时候，自己去睡眠，不在 cpu 上空转呢？我们可以用一个 `is_done` 条件变量，`while (remain > 0) cond_wait(&is_done, &lc);`，让该线程去睡眠，等待消费者消费完来唤醒它。
至此，我们知道了 3 个条件变量的用处。
![1017](./attachments/assets/file-20261220195927366.png)

## 优雅收尾
在线程库中，当 main 函数 return 退出的时候，线程中的 join 函数会阻塞等待线程返回，可是我们本来抢到锁的消费者线程因为栈中没有任何物品了，会一直睡死过去，直到收到 `not_empty`，这样 join 就会一直阻塞。所以我们需要在 main 函数中主动触发 `cond_broadcast(&not_empty)` 唤醒沉睡的消费者线程，如何区分 `not_empty`信号是由生产者线程还是主线程发送的呢？我们用一个 `quit` 变量，如果是主线程触发的，会将 `quit` 置为 1，这样消费者就知道“该下班了”，交出锁，break 退出。
```c
while(top == 0 && !quit){
      cond_wait(&not_empty, &lc);
    }
```
## 实验代码
主线程
```c
//创建 4 个消费者线程
for (int i = 0; i < 4; i++){
      create(consumer);
}

....

//收尾
mutex_lock(&lc);
quit = 1;
cond_broadcast(&not_empty);
mutex_unlock(&lc);
```
全局变量
```c
mutex_t lc = MUTEX_INIT();
cond_t not_full = COND_INIT();
cond_t not_empty = COND_INIT();
cond_t is_done = COND_INIT();
int remain = 0;
int quit = 0;
typedef struct{
  float* out;
  float* inp;
  float* weight;
  float* bias;
  int b; int t; int C; int OC; int start; int end;
}Task;
Task stack[4];
int top = 0;
#define chunk 4

```
生产者（matmul_forward）
```c
void matmul_forward(float* out,
                    float* inp, float* weight, float* bias,
                    int B, int T, int C, int OC) {
    // most of the running time is spent here and in matmul_backward
    // OC is short for "output channels"
    // inp is (B,T,C), weight is (OC, C), bias is (OC)
    // out will be (B,T,OC)
    remain = B * T * 4;
    int K = chunk;
    for (int b = 0; b < B; b++) {
        for (int t = 0; t < T; t++) {
          for(int k = 0 ; k < K ; k++){
            Task task;
            task.out = out; task.inp = inp; task.weight = weight; task.bias = bias;
            task.b = b; task.t = t; task.C = C; task.OC = OC;
            task.start = k * OC / 4;
            task.end = (k + 1) * OC / 4;
            mutex_lock(&lc);
            while(top == 4){
                  cond_wait(&not_full, &lc);
            }
            stack[top++] = task;
            cond_signal(&not_empty);
            mutex_unlock(&lc);
          } 
        }
    }
    mutex_lock(&lc);
    while(remain > 0){
      cond_wait(&is_done, &lc);
    }
    mutex_unlock(&lc);
}

```

消费者
```c
void consumer(){
  while(1){
    mutex_lock(&lc);
    while(top == 0 && !quit){
      cond_wait(&not_empty, &lc);
    }
    if (top == 0 && quit == 1){
      mutex_unlock(&lc);
      break;
    }
    Task task = stack[--top];
    cond_signal(&not_full);
    mutex_unlock(&lc);
    float* out_bt = task.out + task.b * task.t * task.OC + task.t * task.OC;
    float* inp_bt = task.inp + task.b * task.t * task.C + task.t * task.C;
      for (int o = task.start; o < task.end; o++) {
        float val = (task.bias != NULL) ? task.bias[o] : 0.0f;
        float* wrow = task.weight + o*task.C;
        for (int i = 0; i < task.C; i++) {
          val += inp_bt[i] * wrow[i];
        }
        out_bt[o] = val;
       
      }
    mutex_lock(&lc);
    if (--remain == 0) cond_signal(&is_done);
    mutex_unlock(&lc);
  }
}
```

![955](./attachments/assets/file-20261220204442842.png)
时间优化很直观：real 4.42s → 1.86s。
## 结语
对于线程的并行化，最重要的还是要想清楚什么是消费者，什么是生产者，我一开始就没弄清楚生产者就是 `matmul_forward` 本身 🥲，然后想想线程同步的条件是什么。还需要注意的是，由于代码中加锁解锁，循环嵌套这些很多，因此实现的时候不要把一个本应该写在循环外的变量，写到循环里了，持锁后一定要记得解锁。对于 LLM 和线性代数的相关知识，希望以后有机会系统学习一下吧，路漫漫其修远兮。
