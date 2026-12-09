# Indicadores de previsibilidade temporal — análise offline

Esta análise usa exclusivamente os CSVs derivados do pacote de publicação em `simulations/analysis/icit2027_publication_assets_2026-10-27/`, congelado em **27/10/2026 16:43:14 −03:00**. Não lê resultados ativos, não altera o corte e não executa simulações.

## O que os dados permitem medir

Para cada fluxo e execução, `packet_flow_tail_metrics.csv` calcula `upper_tail_excess_us = máximo observado − p99` a partir das métricas exatas por execução já preservadas. Isso mede a distância entre o p99 e o maior atraso observado naquela execução. É um **indicador da extensão da cauda superior**, não jitter pacote a pacote: o arquivo não preserva a ordem das latências nem a série completa de timestamps.

`critical_group_run_metrics.csv` resume os radares (F06/F07) e os freios (F08–F10) por execução. A abscissa é o maior p99 individual entre os fluxos do grupo; a ordenada é, separadamente, o maior `máximo−p99` individual entre eles. Esses dois extremos podem vir de fluxos diferentes. Os pontos grandes nas figuras são medianas entre execuções; barras são IQR. Cada execução, não cada pacote, é a unidade de replicação.

`camera_image_tail_metrics.csv` contém os indicadores disponíveis de conclusão de imagem para C0/C1. O p99 e o máximo são condicionados a imagens completas; a fração completa e o número de imagens incompletas aparecem junto para impedir que uma cauda baixa entre sobreviventes esconda perda de entrega.

Também foi possível usar os `latency_upper_tails.json.gz` preservados para os 120 resultados de L0/A0 (30 por tratamento) e calcular, para F06–F10, o IQR dentro da amostra de latências retida a partir do p99. O script confirma em cada fluxo que o primeiro e o último valores retidos coincidem com o p99 e o máximo do CSV de publicação. Esse **IQR interno da cauda superior** descreve a dispersão das latências aproximadamente acima do p99; continua sem a ordem temporal dos pacotes e, portanto, não é jitter pacote a pacote.

## Leitura dos resultados

No subconjunto A0, L0, o tratamento editorial C3 (CBS/TAS; histórico C4) mostra uma cauda de atraso dos freios mais concentrada que C2 (CBS calibrado; histórico C3), mas opera em latência maior. Nas diferenças pareadas por calendário e seed, as medianas de `C3−C2` para F08–F10 são aproximadamente:

| Fluxo | Δ p99 (µs) | Δ (máximo−p99) (µs) | Pares |
|---|---:|---:|---:|
| F08 | +57,594 | −10,173 | 30 |
| F09 | +57,996 | −10,994 | 30 |
| F10 | +57,587 | −10,813 | 30 |

Isso sustenta uma observação delimitada: nos freios de L0/A0, o C3 tem um intervalo menor entre p99 e máximo observado, acompanhado de um p99 cerca de 58 µs maior. O maior atraso observado dos freios no corte C3 foi aproximadamente **78,461 µs**, abaixo do deadline configurado de 100 µs nas amostras incluídas. Isso não demonstra garantia hard nem isola TAS: C2/C3 são políticas completas com reservas e sincronização diferentes.

A figura do IQR da cauda testa diretamente a comparação com C0/C1. Em L0/A0, o IQR mediano das latências retidas acima do p99 é: F08 = 6,40 µs em C0/C1/C2 contra 0,49 µs em C3; F10 = 2,37/2,38 µs em C0/C1 contra 0,50 µs em C3. Mas não há melhoria uniforme: para F06/F07, C0/C1 têm IQR 0,00 µs e C3 tem 0,73/2,18 µs; F09 é 0,00 µs em C0/C1 e 0,49 µs em C3. Nos freios F08–F10, o p99 de C3 é cerca de 76,8 µs, comparado a 18,7–30,0 µs em C0/C1. A leitura correta é **cauda superior mais concentrada em F08 e F10, com atraso típico mais alto**, não “C3 é mais determinístico em toda a rede”.

Há um resultado de deadline forte, mas é contra C2, não contra C0/C1: em C2/L0/A0, F06 teve **403.446/450.000** misses de deadline e F07 **406.020/450.000**, sem perda de pacotes; C0, C1 e C3 tiveram zero misses nesses fluxos nessa célula. Em C3 os radares mantêm p99 abaixo de 100 µs. Isso mostra que a configuração C3 recupera os deadlines dos radares em comparação com C2, enquanto C0/C1 também já os atendiam nesse ponto. Não demonstra superioridade de TSN sobre C0/C1 em L0/A0.

O padrão não se generaliza a toda a rede. Para F06 em L0/A0, C3 reduz o p99 pareado em cerca de 166,311 µs em relação a C2; em L1, a redução mediana é cerca de 73,859 µs. Porém o indicador de cauda de radar não cai de modo uniforme: em L1, a mediana de `máximo−p99` de F06 é cerca de 8,794 µs em C2 e 11,569 µs em C3. Logo, os dados sustentam melhor atraso de radar nessa comparação específica, mas não uma afirmação geral de menor jitter.

Os dados também não mostram maior repetibilidade entre execuções para todos os fluxos. Por exemplo, o IQR entre execuções do p99 de F08 em L0/A0 é aproximadamente 0 µs em C2 e 0,132 µs em C3. A faixa superior estreita de C3 nos freios é, portanto, uma propriedade da distribuição de atraso dentro da execução resumida por p99/máximo; não equivale a menor variação entre sementes.

## Figuras

- `fig_latency_tail_concentration.{pdf,svg,png}` compara o nível de p99 e o excesso da cauda superior nos radares e freios, execução a execução, em A0/L0–L2. Linha vertical: deadline de 100 µs. C3 tem cobertura A0 de n=30, 21 e 3 para L0, L1 e L2.
- `fig_upper_tail_excess.{pdf,svg,png}` mostra a distribuição do maior excesso `máximo−p99` entre os fluxos de cada grupo por execução. A linha curta marca a mediana. Células sem execuções não são plotadas.
- `fig_upper_one_percent_iqr.{pdf,svg,png}` mostra um heatmap do IQR dentro das latências retidas acima do p99, com o p99 mediano anotado em cada célula. Usa L0/A0, n=30 por tratamento, nos radares e freios. Uma célula mais clara significa cauda retida mais concentrada; os valores de p99 evitam confundir concentração com menor atraso. `*` indica p99 acima do deadline de 100 µs.

As figuras são exploratórias e não devem ser legendadas como “packet jitter”. Uma formulação defensável é “upper-tail latency concentration” ou “dispersion of the retained upper-tail delays”. Os dados sustentam essa descrição de forma localizada para alguns freios, mas **não sustentam** que C2 e C3, em conjunto, sejam mais determinísticos que C0/C1 em toda a rede. A alegação “TSN deterministically reduces jitter” não é sustentada: não há sequência pacote a pacote e o contraste C2/C3 não isola TAS.

## Arquivos e reprodução

- `packet_flow_tail_metrics.csv`: p99, máximo, `máximo−p99`, misses, perdas e calendário por fluxo/execução.
- `critical_group_run_metrics.csv`: métricas por execução dos grupos de radar e freios.
- `critical_group_summary.csv`: medianas, quartis e IQR entre execuções.
- `paired_tail_metrics_C3_minus_C2.csv`: diferenças pareadas, apenas quando célula, seed e assinatura do calendário coincidem; C2−C3 é comparação de políticas completas.
- `camera_image_tail_metrics.csv`: conclusão e cauda de imagens C0/C1.
- `upper_tail_distribution_runs.csv` e `upper_tail_distribution_summary.csv`: IQR da amostra retida acima do p99, por fluxo e execução, em L0/A0; p99 e máximo conferidos contra os derivados congelados.
- `analysis_manifest.json`: corte, hashes de entradas, mapeamento editorial/histórico e limites de interpretação.
- `generate_predictability.py`: regeneração dos CSVs e figuras, sem simulação.

Comando:

```bash
MPLCONFIGDIR=/tmp/mpl-icit-jitter /home/jonatan/omnetpp/.venv/bin/python3 simulations/analysis/icit_temporal_predictability_2026-11-12/generate_predictability.py
```

Mapeamento usado: artigo C0/C1/C2/C3 = históricos C0/C1/C3/C4. A composição do corte não inclui execuções posteriores.
