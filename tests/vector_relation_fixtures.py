"""Hand-authored test relations; not runtime extraction or generalization proof."""
from fpga_agent.public_relations import validate_relation
from fpga_agent.vector_relations import vector_scenarios
from fpga_agent.test_scenarios import render_scenarios


def capture_testbench(contract,prompt,*,rising,output='captured'):
    row=dict(kind='sticky_event',signals=dict(clock='clk',reset='reset',data='data',output=output),
        parameters={'priority':['reset','update'],'reset_value':0,'from':int(not rising),
            'to':int(rising),'history_reset':'unspecified'},quotes=[prompt.strip()])
    # Keep the fixture excerpt within the public relation's existing bound.
    relation=validate_relation(row,prompt,contract)
    return render_scenarios(vector_scenarios(relation,contract),contract)
